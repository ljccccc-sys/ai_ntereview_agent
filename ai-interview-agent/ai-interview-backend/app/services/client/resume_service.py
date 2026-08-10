import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Dict
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models.resume import Resume
from app.core.config import settings
from app.exceptions.http_exceptions import NotFoundError, ServerError

logger = logging.getLogger(__name__)

# 简历上传目录
UPLOAD_DIR = os.path.join(settings.UPLOAD_ROOT, "resumes")
os.makedirs(UPLOAD_DIR, exist_ok=True)


class ResumeService:

    @staticmethod
    async def create_and_enqueue(
        db: AsyncSession,
        user_id: int,
        file_content: bytes,
        file_name: str,
        target_position: str
    ) -> Dict:
        """Persist the upload and enqueue parsing without blocking the HTTP request."""
        safe_file_name = f"{user_id}_{uuid.uuid4().hex}.pdf"
        file_path = os.path.join(UPLOAD_DIR, safe_file_name)
        with open(file_path, "wb") as f:
            f.write(file_content)

        # 创建简历记录
        resume = Resume(
            user_id=user_id,
            file_url=file_path,
            file_name=file_name,
            target_position=target_position,
            status="pending",
            stage="pending",
            progress=0,
        )
        db.add(resume)
        await db.commit()
        await db.refresh(resume)

        try:
            from app.schedule.jobs.resume_tasks import parse_resume_task

            celery_task_id = uuid.uuid4().hex
            resume.celery_task_id = celery_task_id
            resume.status = "queued"
            resume.stage = "queued"
            resume.progress = 1
            await db.commit()
            parse_resume_task.apply_async(args=[resume.id], task_id=celery_task_id)
        except Exception as exc:
            logger.exception("Failed to enqueue resume parse job resume_id=%s", resume.id)
            await db.rollback()
            resume.status = "failed"
            resume.stage = "enqueue_failed"
            resume.progress = 100
            resume.error_message = "简历解析任务提交失败"
            resume.completed_at = datetime.now(timezone.utc)
            await db.commit()
            raise ServerError(message="简历解析任务提交失败") from exc

        return {
            "resume_id": resume.id,
            "task_id": resume.id,
            "status": resume.status,
            "status_url": f"{settings.API_V1_STR}/resumes/{resume.id}/status",
            "message": "简历已上传，正在异步解析",
        }

    @staticmethod
    def _extract_pdf_text(file_path: str) -> str:
        """从 PDF 文件中提取文本内容"""
        import pdfplumber
        text = ""
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text += page_text + "\n"
        return text

    @staticmethod
    async def get_resume(db: AsyncSession, resume_id: int, user_id: int) -> Dict:
        """根据 ID 获取简历详情"""
        query = select(Resume).where(
            Resume.id == resume_id,
            Resume.user_id == user_id
        )
        result = await db.execute(query)
        resume = result.scalar_one_or_none()

        if not resume:
            raise NotFoundError(message="简历不存在")

        parsed_content = None
        if resume.parsed_content:
            try:
                parsed_content = json.loads(resume.parsed_content)
            except json.JSONDecodeError:
                parsed_content = None

        analysis = None
        if resume.analysis:
            try:
                analysis = json.loads(resume.analysis)
            except json.JSONDecodeError:
                analysis = None

        return {
            "resume_id": resume.id,
            "task_id": resume.id,
            "status": resume.status,
            "progress": resume.progress,
            "stage": resume.stage,
            "retry_count": resume.retry_count,
            "error_message": resume.error_message,
            "file_name": resume.file_name,
            "target_position": resume.target_position,
            "parsed_content": parsed_content,
            "analysis": analysis,
            "created_at": resume.created_at.isoformat() if resume.created_at else None,
            "updated_at": resume.updated_at.isoformat() if resume.updated_at else None,
            "started_at": resume.started_at.isoformat() if resume.started_at else None,
            "completed_at": resume.completed_at.isoformat() if resume.completed_at else None,
        }

    @staticmethod
    async def get_status(db: AsyncSession, resume_id: int, user_id: int) -> Dict:
        query = select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id)
        result = await db.execute(query)
        resume = result.scalar_one_or_none()
        if not resume:
            raise NotFoundError(message="简历不存在")

        return {
            "resume_id": resume.id,
            "task_id": resume.id,
            "status": resume.status,
            "progress": resume.progress,
            "stage": resume.stage,
            "retry_count": resume.retry_count,
            "error_message": resume.error_message,
            "created_at": resume.created_at.isoformat() if resume.created_at else None,
            "updated_at": resume.updated_at.isoformat() if resume.updated_at else None,
            "started_at": resume.started_at.isoformat() if resume.started_at else None,
            "completed_at": resume.completed_at.isoformat() if resume.completed_at else None,
        }

    @staticmethod
    async def get_user_resumes(db: AsyncSession, user_id: int) -> list:
        """获取用户的所有简历列表"""
        query = select(Resume).where(
            Resume.user_id == user_id
        ).order_by(Resume.created_at.desc())
        result = await db.execute(query)
        resumes = result.scalars().all()

        return [
            {
                "resume_id": r.id,
                "file_name": r.file_name,
                "target_position": r.target_position,
                "status": r.status,
                "progress": r.progress,
                "stage": r.stage,
                "created_at": r.created_at.isoformat() if r.created_at else None
            }
            for r in resumes
        ]


resume_service = ResumeService()
