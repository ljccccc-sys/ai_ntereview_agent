import asyncio
import json
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.db.base import create_scheduler_engine, create_scheduler_session_factory
from app.models.resume import Resume
from app.services.client.ai_service import AIService
from app.services.client.resume_service import ResumeService
from app.services.common.metrics import metrics
from app.core.observability import traced_span
from app.exceptions.http_exceptions import ExternalModelUnavailable


logger = logging.getLogger(__name__)


class PermanentResumeParseError(ValueError):
    pass


async def _update_resume(resume_id: int, **values) -> None:
    engine = create_scheduler_engine()
    session_factory = create_scheduler_session_factory(engine)
    try:
        async with session_factory() as db:
            result = await db.execute(select(Resume).where(Resume.id == resume_id).with_for_update())
            resume = result.scalar_one_or_none()
            if resume:
                for key, value in values.items():
                    setattr(resume, key, value)
                await db.commit()
    finally:
        await engine.dispose()


async def _process_resume(resume_id: int, celery_task_id: str, retry_count: int) -> dict:
    engine = create_scheduler_engine()
    session_factory = create_scheduler_session_factory(engine)
    try:
        async with session_factory() as db:
            result = await db.execute(select(Resume).where(Resume.id == resume_id).with_for_update())
            resume = result.scalar_one_or_none()
            if not resume:
                raise PermanentResumeParseError("简历不存在")
            if resume.status == "completed":
                return {"status": "completed", "resume_id": resume_id, "idempotent": True}
            if resume.status == "parsing" and resume.celery_task_id not in (None, celery_task_id):
                return {"status": "skipped", "resume_id": resume_id, "reason": "already_running"}

            resume.celery_task_id = celery_task_id
            resume.status = "parsing"
            resume.stage = "extracting_text"
            resume.progress = 10
            resume.retry_count = retry_count
            resume.error_message = None
            resume.started_at = resume.started_at or datetime.now(timezone.utc)
            if resume.created_at:
                queue_delay_ms = (datetime.now(timezone.utc) - resume.created_at).total_seconds() * 1000
                metrics.observe("resume_parse_queue_delay_ms", max(queue_delay_ms, 0), status="started")
            file_path = resume.file_url
            target_position = resume.target_position or ""
            await db.commit()

        with traced_span("resume.extract_text", resume_id=resume_id):
            resume_text = ResumeService._extract_pdf_text(file_path)
        if not resume_text.strip():
            raise PermanentResumeParseError("无法从 PDF 中提取文本内容")

        await _update_resume(resume_id, stage="parsing_resume", progress=40)
        with traced_span("resume.parse", resume_id=resume_id):
            parsed = await AIService.parse_resume(resume_text)

        await _update_resume(resume_id, stage="analyzing_resume", progress=75)
        with traced_span("resume.analyze", resume_id=resume_id):
            analysis = await AIService.analyze_resume(parsed, target_position)

        await _update_resume(
            resume_id,
            parsed_content=json.dumps(parsed, ensure_ascii=False),
            analysis=json.dumps(analysis, ensure_ascii=False),
            status="completed",
            stage="completed",
            progress=100,
            error_message=None,
            completed_at=datetime.now(timezone.utc),
        )
        return {"status": "completed", "resume_id": resume_id}
    finally:
        await engine.dispose()


@celery_app.task(bind=True, max_retries=3, time_limit=900, soft_time_limit=840)
def parse_resume_task(self, resume_id: int):
    started = time.perf_counter()
    outcome = "failed"
    try:
        result = asyncio.run(_process_resume(resume_id, self.request.id, self.request.retries))
        outcome = result["status"]
        metrics.increment("resume_parse_jobs_total", status=result["status"])
        return result
    except PermanentResumeParseError as exc:
        asyncio.run(_update_resume(
            resume_id,
            status="failed",
            stage="failed",
            progress=100,
            error_message=str(exc)[:1000],
            completed_at=datetime.now(timezone.utc),
        ))
        metrics.increment("resume_parse_jobs_total", status="failed")
        raise
    except Exception as exc:
        will_retry = self.request.retries < self.max_retries
        outcome = "retrying" if will_retry else "failed"
        next_retry_count = self.request.retries + 1
        if isinstance(exc, ExternalModelUnavailable):
            public_error = "外部模型服务暂时不可用，系统将自动重试"
        elif will_retry:
            public_error = "简历解析暂时失败，系统将自动重试"
        else:
            public_error = "简历解析失败，请稍后重试"
        asyncio.run(_update_resume(
            resume_id,
            status="retrying" if will_retry else "failed",
            stage="retrying" if will_retry else "failed",
            progress=25 if will_retry else 100,
            retry_count=next_retry_count,
            error_message=public_error,
            completed_at=None if will_retry else datetime.now(timezone.utc),
        ))
        metrics.increment("resume_parse_retries_total" if will_retry else "resume_parse_jobs_total", status="retrying" if will_retry else "failed")
        logger.exception("Resume parse task failed resume_id=%s retry=%s", resume_id, next_retry_count)
        if will_retry:
            raise self.retry(exc=exc, countdown=min(30 * (2 ** self.request.retries), 300))
        raise
    finally:
        metrics.observe(
            "resume_parse_duration_ms",
            (time.perf_counter() - started) * 1000,
            status=outcome,
        )
