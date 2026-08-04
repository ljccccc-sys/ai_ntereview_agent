import logging
from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.question_feedback import QuestionFeedback
from app.models.question_bank import QuestionBank
from app.models.user import User

logger = logging.getLogger(__name__)


class QuestionFeedbackService:

    @staticmethod
    async def create(db: AsyncSession, user_id: int, data: dict) -> QuestionFeedback:
        """用户提交题目质疑"""
        fb = QuestionFeedback(
            user_id=user_id,
            interview_id=data["interview_id"],
            question_bank_id=data.get("question_bank_id"),
            question_text=data["question_text"],
            feedback_type=data["feedback_type"],
            content=data["content"],
        )
        db.add(fb)
        await db.commit()
        await db.refresh(fb)
        logger.info(f"用户 {user_id} 提交了题目反馈 #{fb.id}")
        return fb

    @staticmethod
    async def get_list(
        db: AsyncSession,
        page: int = 1,
        size: int = 20,
        status: str | None = None,
    ) -> dict:
        """管理员分页查询反馈列表"""
        stmt = select(QuestionFeedback).options(joinedload(QuestionFeedback.user))
        if status:
            stmt = stmt.where(QuestionFeedback.status == status)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await db.execute(count_stmt)).scalar_one()

        stmt = stmt.order_by(QuestionFeedback.created_at.desc()).offset((page - 1) * size).limit(size)
        rows = (await db.execute(stmt)).unique().scalars().all()

        items = []
        for fb in rows:
            items.append({
                "id": fb.id,
                "user_id": fb.user_id,
                "interview_id": fb.interview_id,
                "question_bank_id": fb.question_bank_id,
                "question_text": fb.question_text,
                "feedback_type": fb.feedback_type,
                "content": fb.content,
                "status": fb.status,
                "admin_notes": fb.admin_notes,
                "resolved_by": fb.resolved_by,
                "created_at": fb.created_at.isoformat() if fb.created_at else None,
                "updated_at": fb.updated_at.isoformat() if fb.updated_at else None,
                "user_email": fb.user.email if hasattr(fb, 'user') and fb.user else None,
            })

        return {"items": items, "total": total, "page": page, "size": size}

    @staticmethod
    async def get_by_id(db: AsyncSession, feedback_id: int) -> dict | None:
        """获取单条反馈详情"""
        stmt = select(QuestionFeedback).options(joinedload(QuestionFeedback.user)).where(QuestionFeedback.id == feedback_id)
        row = (await db.execute(stmt)).unique().scalar_one_or_none()
        if not row:
            return None
        return {
            "id": row.id,
            "user_id": row.user_id,
            "interview_id": row.interview_id,
            "question_bank_id": row.question_bank_id,
            "question_text": row.question_text,
            "feedback_type": row.feedback_type,
            "content": row.content,
            "status": row.status,
            "admin_notes": row.admin_notes,
            "resolved_by": row.resolved_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "user_email": row.user.email if hasattr(row, 'user') and row.user else None,
        }

    @staticmethod
    async def review(db: AsyncSession, feedback_id: int, admin_id: int, status: str, notes: str | None) -> bool:
        """管理员审核反馈"""
        result = await db.execute(
            update(QuestionFeedback)
            .where(QuestionFeedback.id == feedback_id)
            .values(status=status, admin_notes=notes, resolved_by=admin_id)
        )
        await db.commit()
        return result.rowcount > 0

    @staticmethod
    async def apply_and_fix(db: AsyncSession, feedback_id: int, admin_id: int, question_data: dict) -> bool:
        """
        应用反馈：更新题库题目 + 修改反馈状态为 resolved。
        仅当 feedback 关联了题库题目时才可执行。
        """
        fb = await db.get(QuestionFeedback, feedback_id)
        if not fb or not fb.question_bank_id:
            return False

        q = await db.get(QuestionBank, fb.question_bank_id)
        if not q:
            return False

        for field, val in question_data.items():
            if val is not None and hasattr(q, field):
                setattr(q, field, val)

        fb.status = "resolved"
        fb.resolved_by = admin_id

        await db.commit()
        logger.info(f"管理员 {admin_id} 已应用反馈 #{feedback_id} 到题库题目 #{fb.question_bank_id}")
        return True
