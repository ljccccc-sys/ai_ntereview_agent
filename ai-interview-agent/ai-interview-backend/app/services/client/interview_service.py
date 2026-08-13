import asyncio
import json
import logging
import time
import uuid
from collections import Counter
from decimal import Decimal
from typing import Dict, List

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.exceptions.http_exceptions import (
    AIOutputError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.models.interview import Interview
from app.models.interview_message import InterviewMessage
from app.models.answer_evaluation_cache import AnswerEvaluationCache
from app.models.position_template import PositionTemplate
from app.models.resume import Resume
from app.services.backoffice.question_bank_service import QuestionBankService
from app.services.client.ai_service import AIService, AI_FALLBACK_GENERATION_PROMPT_VERSION
from app.services.client.interview_blueprint import InterviewBlueprint
from app.services.common.metrics import metrics
from app.services.common.question_scope import infer_domain_tag, max_ai_questions
from app.services.common.retrieval import (
    normalize_hybrid_percent,
    resolve_retrieval_mode,
    retrieval_rollout_bucket,
)
from app.evaluation.answer_scoring import (
    PROMPT_VERSION,
    RUBRIC_VERSION,
    build_evaluation_fingerprint,
    scoring_versions,
)
from app.services.common.redis import redis_client
from app.utils.text_normalizer import normalize_text

logger = logging.getLogger(__name__)


def _legacy_evaluation_payload(evaluation: dict, question_source: str = "from_bank") -> dict:
    """Keep mocked/legacy evaluators compatible with the versioned result shape."""
    result = dict(evaluation)
    score = float(result.get("score", 0))
    result.setdefault(
        "dimensions",
        {
            "correctness": score,
            "completeness": score,
            "relevance": score,
            "clarity": score,
        },
    )
    result.setdefault("covered_key_points", [])
    result.setdefault("missing_key_points", [])
    result.setdefault("evidence", [])
    result.setdefault("confidence", 0.5)
    result.setdefault("follow_up", False)
    rubric_version, prompt_version = scoring_versions(question_source)
    result.setdefault("rubric_version", rubric_version)
    result.setdefault("prompt_version", prompt_version)
    result.setdefault(
        "scoring_profile",
        "ai_fallback" if question_source == "ai_fallback" else "question_bank",
    )
    return result


def _safe_json_loads(value: str | None) -> dict | None:
    if not value:
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _build_retrieval_query(
    target_position: str,
    parsed_resume: dict,
    template: PositionTemplate | None = None,
) -> str:
    """Build the embedding query from display text; metadata uses position_tag."""
    skills = parsed_resume.get("skills") or []
    if isinstance(skills, list):
        top_skills = " ".join(str(skill) for skill in skills[:8])
    else:
        top_skills = str(skills)[:200]
    template_keywords = []
    if template:
        template_keywords.extend(template.core_skills or [])
        template_keywords.extend(template.nice_to_have_skills or [])
        template_keywords.extend(template.recommended_query_keywords or [])
        template_keywords.extend(template.focus_topics or [])
    return " ".join(
        part for part in [target_position, top_skills, " ".join(map(str, template_keywords[:12]))]
        if part
    ).strip()


def _merge_candidates(primary: list[dict], fallback: list[dict]) -> list[dict]:
    """Keep position-specific ranking first and append unique general candidates."""
    result: list[dict] = []
    seen_ids: set[int] = set()
    seen_texts: set[str] = set()
    for candidate in [*primary, *fallback]:
        candidate_id = int(candidate["id"])
        normalized = normalize_text(candidate.get("question") or "")
        if candidate_id in seen_ids or not normalized or normalized in seen_texts:
            continue
        result.append(candidate)
        seen_ids.add(candidate_id)
        seen_texts.add(normalized)
    return result


def _missing_blueprint_categories(
    blueprint: InterviewBlueprint,
    selected: list[dict],
) -> list[str]:
    remaining = Counter(blueprint.category_counts)
    remaining.subtract(item.get("category") for item in selected)
    return [category for category, count in remaining.items() if count > 0]


GENERAL_CATEGORY_QUERY_HINTS = {
    "behavioral": "self introduction teamwork communication conflict learning career motivation",
    "project": "project architecture implementation challenge tradeoff debugging delivery",
    "technical": (
        "common engineering fundamentals database SQL MySQL Redis cache network API "
        "concurrency message queue Kafka"
    ),
    "system_design": (
        "system design scalability availability database cache queue consistency "
        "rate limiting observability"
    ),
}


def _resume_generation_signals(parsed_resume: dict) -> list[str]:
    skills = parsed_resume.get("skills") or []
    if not isinstance(skills, list):
        skills = [skills]
    return [str(skill).strip()[:100] for skill in skills[:8] if str(skill).strip()]


def _attach_ai_generation_basis(
    questions: list[dict],
    *,
    parsed_resume: dict,
    target_position: str,
    difficulty: str,
    blueprint: InterviewBlueprint,
    seed_questions: list[dict],
) -> list[dict]:
    seed_bank_ids = [int(item["id"]) for item in seed_questions]
    fallback_count = sum(item.get("source") == "ai_fallback" for item in questions)
    common_basis = {
        "schema_version": 1,
        "strategy": "seeded_blueprint_gap" if seed_bank_ids else "full_blueprint_fallback",
        "prompt_version": AI_FALLBACK_GENERATION_PROMPT_VERSION,
        "model": settings.DEEPSEEK_MODEL,
        "target_position": target_position,
        "difficulty": difficulty,
        "blueprint": blueprint.as_dict(),
        "requested_fallback_count": fallback_count,
        "seed_bank_ids": seed_bank_ids,
        "resume_skill_signals": _resume_generation_signals(parsed_resume),
    }
    for question in questions:
        if question.get("source") == "ai_fallback":
            question["generation_basis"] = {
                **common_basis,
                "generated_category": question.get("category"),
            }
        else:
            question.pop("generation_basis", None)
    return questions


class InterviewService:
    @staticmethod
    async def _recent_bank_ids(
        db: AsyncSession,
        user_id: int | None,
        position_tag: str,
    ) -> set[int]:
        if user_id is None or settings.RAG_RECENT_INTERVIEWS <= 0:
            return set()
        rows = (
            await db.execute(
                select(Interview.questions_data)
                .where(
                    Interview.user_id == user_id,
                    Interview.position_tag == position_tag,
                    Interview.status == "completed",
                )
                .order_by(Interview.created_at.desc())
                .limit(settings.RAG_RECENT_INTERVIEWS)
            )
        ).scalars().all()
        result: set[int] = set()
        for questions in rows:
            for question in questions or []:
                bank_id = question.get("bank_id") if isinstance(question, dict) else None
                if bank_id:
                    result.add(int(bank_id))
        return result

    @staticmethod
    async def _generate_questions_with_rag(
        db: AsyncSession,
        parsed_resume: dict,
        position_tag: str,
        target_position: str,
        difficulty: str,
        total_questions: int,
        template: PositionTemplate | None = None,
        user_id: int | None = None,
        return_metadata: bool = False,
    ):
        query = _build_retrieval_query(target_position, parsed_resume, template)
        recall_k = max(
            settings.QUESTION_BANK_TOP_K,
            total_questions * settings.QUESTION_BANK_RECALL_FACTOR,
        )
        mode = resolve_retrieval_mode(
            settings.RAG_RETRIEVAL_MODE,
            settings.RAG_HYBRID_PERCENT,
            user_id,
        )
        rollout_percent = (
            100
            if settings.RAG_RETRIEVAL_MODE == "hybrid"
            else normalize_hybrid_percent(settings.RAG_HYBRID_PERCENT)
        )
        rollout_bucket = retrieval_rollout_bucket(user_id)
        blueprint = InterviewBlueprint.build(total_questions, difficulty)
        recent_ids = await InterviewService._recent_bank_ids(db, user_id, position_tag)
        scope_mode = settings.QUESTION_SCOPE_MODE
        effective_scope_mode = "layered" if scope_mode == "layered" else "legacy"
        position_domain = (
            template.category if template and template.category in {"backend", "frontend", "ai", "general"}
            else infer_domain_tag(position_tag)
        )

        retrieval_started = time.perf_counter()
        candidates = await QuestionBankService.retrieve_questions(
            query=query,
            db=db,
            k=recall_k,
            position_tag=position_tag,
            difficulty=None,
            min_score=settings.QUESTION_BANK_MIN_SCORE,
            mode=mode,
            recent_question_ids=recent_ids,
            scope_mode=effective_scope_mode,
            position_domain=position_domain,
        )
        primary_candidate_count = len(candidates)
        primary_selected = blueprint.select_candidates(candidates)
        general_candidates: list[dict] = []
        if (
            settings.GENERAL_QUESTION_FALLBACK_ENABLED
            and len(primary_selected) < total_questions
        ):
            for category in _missing_blueprint_categories(blueprint, primary_selected):
                general_query = f"{query} {GENERAL_CATEGORY_QUERY_HINTS[category]}"
                general_candidates.extend(
                    await QuestionBankService.retrieve_questions(
                        query=general_query,
                        db=db,
                        k=recall_k,
                        position_tag=None,
                        difficulty=None,
                        category=category,
                        min_score=settings.GENERAL_QUESTION_MIN_SCORE,
                        mode=mode,
                        recent_question_ids=recent_ids,
                        scope_mode="legacy",
                        position_domain=position_domain,
                    )
                )
            primary_ids = {int(item["id"]) for item in candidates}
            for item in general_candidates:
                if int(item["id"]) not in primary_ids:
                    item["selection_tier"] = "general_fallback"
                    item["match_reasons"] = [
                        *item.get("match_reasons", []),
                        "general_question_fallback",
                    ]
            candidates = _merge_candidates(candidates, general_candidates)
        retrieval_duration_ms = round(
            (time.perf_counter() - retrieval_started) * 1000,
            3,
        )
        selected = blueprint.select_candidates(candidates)
        ai_question_limit = max_ai_questions(
            total_questions,
            settings.AI_QUESTION_MAX_RATIO,
            settings.AI_QUESTION_FALLBACK_ENABLED,
        )
        shadow = None
        if scope_mode == "shadow":
            shadow_candidates = await QuestionBankService.retrieve_questions(
                query=query,
                db=db,
                k=recall_k,
                position_tag=position_tag,
                difficulty=None,
                min_score=settings.QUESTION_BANK_MIN_SCORE,
                mode=mode,
                recent_question_ids=recent_ids,
                scope_mode="layered",
                position_domain=position_domain,
            )
            shadow_selected = blueprint.select_candidates(shadow_candidates)
            shadow_missing = total_questions - len(shadow_selected)
            formal_ids = {item["id"] for item in candidates}
            shadow_ids = {item["id"] for item in shadow_candidates}
            shadow = {
                "candidate_count": len(shadow_candidates),
                "selected_bank_ids": [item["id"] for item in shadow_selected],
                "missing_slots": shadow_missing,
                "ai_question_limit": ai_question_limit,
                "would_start": shadow_missing <= ai_question_limit,
                "overlap_count": len(formal_ids.intersection(shadow_ids)),
                "tier_counts": {
                    tier: sum(
                        item.get("selection_tier") == tier
                        for item in shadow_candidates
                    )
                    for tier in ("primary", "compatible", "domain_shared", "general")
                },
            }
        metadata = {
            "metadata_schema_version": 2,
            "mode": mode,
            "version": settings.RAG_RETRIEVAL_VERSION if mode == "hybrid" else "vector-v1",
            "rollout_percent": rollout_percent,
            "rollout_bucket": rollout_bucket,
            "retrieval_duration_ms": retrieval_duration_ms,
            "scope_mode": scope_mode,
            "effective_scope_mode": effective_scope_mode,
            "position_domain": position_domain,
            "blueprint": blueprint.as_dict(),
            "candidate_count": len(candidates),
            "primary_candidate_count": primary_candidate_count,
            "general_fallback_candidate_count": len(general_candidates),
            "general_fallback_selected_ids": [
                item["id"]
                for item in selected
                if item.get("selection_tier") == "general_fallback"
            ],
            "selected_bank_ids": [item["id"] for item in selected],
            "recent_penalized_ids": sorted(recent_ids.intersection({item["id"] for item in candidates})),
            "tier_counts": {
                tier: sum(item.get("selection_tier") == tier for item in candidates)
                for tier in ("primary", "compatible", "domain_shared", "general")
            },
            "bank_fill_count": len(selected),
            "missing_slots": total_questions - len(selected),
            "ai_question_limit": ai_question_limit,
            "shadow": shadow,
        }
        logger.info(
            "[RAG] recalled=%s selected=%s position_tag=%s mode=%s scope_mode=%s blueprint=%s",
            len(candidates),
            len(selected),
            position_tag,
            mode,
            scope_mode,
            blueprint.category_counts,
        )
        metrics.increment(
            "rag_blueprint_total",
            mode=mode,
            position_tag=position_tag,
            scope_mode=scope_mode,
        )
        missing_slots = total_questions - len(selected)
        if missing_slots > ai_question_limit:
            metrics.increment(
                "rag_blueprint_blocked_total",
                position_tag=position_tag,
                reason="ai_limit",
            )
            raise AIOutputError(
                message=(
                    f"题库只能填充 {len(selected)}/{total_questions} 道题，"
                    f"超过本场最多 {ai_question_limit} 道 AI 补题限制"
                )
            )
        if len(selected) == total_questions:
            try:
                questions = await AIService.select_and_adapt_questions(
                    candidates=selected,
                    parsed_resume=parsed_resume,
                    target_position=target_position,
                    difficulty=difficulty,
                    target_n=total_questions,
                    blueprint=blueprint,
                )
            except Exception as exc:
                logger.warning("AI question selection failed; using deterministic candidates: %s", exc)
                metrics.increment("rag_question_fallback_total", reason="selection_failed")
                questions = [
                    {
                        "index": index,
                        "question": candidate["question"],
                        "category": candidate["category"],
                        "bank_id": candidate["id"],
                        "question_revision": int(candidate.get("revision") or 1),
                        "reference_answer": candidate.get("reference_answer"),
                        "key_points": candidate.get("key_points"),
                        "source": "from_bank",
                    }
                    for index, candidate in enumerate(selected)
                ]
        elif selected:
            try:
                questions = await AIService.generate_with_seeds(
                    seed_questions=selected,
                    parsed_resume=parsed_resume,
                    target_position=target_position,
                    difficulty=difficulty,
                    target_n=total_questions,
                    blueprint=blueprint,
                )
            except Exception as exc:
                raise AIOutputError(message="题库不足且 AI 补题失败，请稍后重试") from exc
        else:
            try:
                questions = await AIService.generate_questions(
                    parsed_resume=parsed_resume,
                    target_position=target_position,
                    difficulty=difficulty,
                    count=total_questions,
                    blueprint=blueprint,
                )
            except Exception as exc:
                raise AIOutputError(message="题库为空且 AI 出题失败，请稍后重试") from exc

        questions = blueprint.normalize_questions(questions)
        blueprint.validate_questions(questions)
        questions = _attach_ai_generation_basis(
            questions,
            parsed_resume=parsed_resume,
            target_position=target_position,
            difficulty=difficulty,
            blueprint=blueprint,
            seed_questions=selected,
        )
        ai_question_count = sum(
            not question.get("bank_id") or question.get("source") != "from_bank"
            for question in questions
        )
        if ai_question_count > ai_question_limit:
            raise AIOutputError(
                message=(
                    f"AI 补题数量 {ai_question_count} 超过本场限制 {ai_question_limit}"
                )
            )
        metadata["ai_question_count"] = ai_question_count
        metrics.increment(
            "rag_questions_selected_total",
            value=len(questions) - ai_question_count,
            source="bank",
            position_tag=position_tag,
        )
        if ai_question_count:
            metrics.increment(
                "rag_questions_selected_total",
                value=ai_question_count,
                source="ai",
                position_tag=position_tag,
            )
        return (questions, metadata) if return_metadata else questions

    @staticmethod
    async def start_interview(
        db: AsyncSession,
        user_id: int,
        resume_id: int,
        position_tag: str,
        difficulty: str,
        total_questions: int,
    ) -> Dict:
        resume = (
            await db.execute(
                select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id)
            )
        ).scalar_one_or_none()
        if not resume:
            raise NotFoundError(message="简历不存在")
        if resume.status != "completed":
            raise ValidationError(message="简历尚未解析完成")

        template = (
            await db.execute(
                select(PositionTemplate).where(
                    PositionTemplate.position_tag == position_tag,
                    PositionTemplate.is_active == True,
                )
            )
        ).scalar_one_or_none()
        if not template:
            raise ValidationError(message="岗位标签不存在或已停用")

        target_position = template.title
        try:
            parsed_resume = json.loads(resume.parsed_content)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValidationError(message="简历解析结果无效") from exc

        questions, retrieval_metadata = await InterviewService._generate_questions_with_rag(
            db=db,
            parsed_resume=parsed_resume,
            position_tag=position_tag,
            target_position=target_position,
            difficulty=difficulty,
            total_questions=total_questions,
            template=template,
            user_id=user_id,
            return_metadata=True,
        )
        if len(questions) != total_questions:
            raise AIOutputError(message="AI 返回的题目数量不正确")

        bank_ids = [question.get("bank_id") for question in questions if question.get("bank_id")]
        if bank_ids:
            await QuestionBankService.increment_use_count(db, bank_ids)

        interview = Interview(
            user_id=user_id,
            resume_id=resume_id,
            position_tag=position_tag,
            target_position=target_position,
            difficulty=difficulty,
            total_questions=total_questions,
            current_question_index=0,
            version=0,
            questions_data=questions,
            status="in_progress",
            retrieval_version=retrieval_metadata["version"],
            retrieval_metadata=retrieval_metadata,
        )
        db.add(interview)
        await db.flush()
        db.add(
            InterviewMessage(
                interview_id=interview.id,
                role="interviewer",
                content=questions[0]["question"],
                question_index=0,
            )
        )
        await db.commit()

        return {
            "interview_id": interview.id,
            "position_tag": position_tag,
            "target_position": target_position,
            "first_question": questions[0]["question"],
            "question_index": 0,
            "total_questions": total_questions,
        }

    @staticmethod
    def _state_data(interview: Interview) -> dict:
        return {
            "status": interview.status,
            "current_question_index": interview.current_question_index,
            "version": interview.version,
        }

    @staticmethod
    def _response_from_message(interview: Interview, message: InterviewMessage) -> dict:
        question_index = int(message.question_index)
        is_finished = question_index + 1 >= interview.total_questions
        next_question = None
        if not is_finished:
            next_question = interview.questions_data[question_index + 1]["question"]
        evaluation_details = _safe_json_loads(message.evaluation_details)
        return {
            "score": float(message.score),
            "feedback": message.feedback or "",
            "evaluation_details": evaluation_details,
            "evaluation_version": message.evaluation_version,
            "evaluation_source": message.evaluation_source,
            "question_index": question_index,
            "is_finished": is_finished,
            "next_question": next_question,
        }

    @staticmethod
    async def _load_submission_context(
        db: AsyncSession,
        interview_id: int,
        message_id: int,
        claimed_version: int,
        idempotency_key: str,
    ) -> dict:
        interview = await db.get(Interview, interview_id)
        message = await db.get(InterviewMessage, message_id)
        resume = await db.get(Resume, interview.resume_id)
        try:
            parsed_resume = json.loads(resume.parsed_content) if resume and resume.parsed_content else {}
        except json.JSONDecodeError:
            parsed_resume = {}

        messages = (
            await db.execute(
                select(InterviewMessage)
                .where(InterviewMessage.interview_id == interview_id)
                .order_by(InterviewMessage.id)
            )
        ).scalars().all()
        history = []
        prior_answers: dict[int, dict] = {}
        for item in messages:
            if item.id == message_id:
                continue
            is_valid_candidate = (
                item.role == "candidate"
                and item.score is not None
                and item.evaluation_status != "failed"
            )
            if item.role == "interviewer" or is_valid_candidate:
                history.append({"role": item.role, "content": item.content})
            if is_valid_candidate and item.question_index not in prior_answers:
                details = _safe_json_loads(item.evaluation_details)
                prior_answers[item.question_index] = {
                    "answer": item.content,
                    "score": float(item.score),
                    "feedback": item.feedback or "",
                    "evaluation_details": details,
                }

        await db.commit()
        return {
            "replay": False,
            "interview_id": interview_id,
            "message_id": message_id,
            "idempotency_key": idempotency_key,
            "claimed_version": claimed_version,
            "question_index": int(message.question_index),
            "answer": message.content,
            "questions": interview.questions_data,
            "total_questions": interview.total_questions,
            "target_position": interview.target_position,
            "parsed_resume": parsed_resume,
            "chat_history": history,
            "prior_answers": prior_answers,
        }

    @staticmethod
    async def prepare_answer_submission(
        db: AsyncSession,
        user_id: int,
        interview_id: int,
        question_index: int,
        answer: str,
        idempotency_key: str,
    ) -> dict:
        interview = (
            await db.execute(
                select(Interview).where(
                    Interview.id == interview_id,
                    Interview.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not interview:
            raise NotFoundError(message="面试记录不存在")

        existing = (
            await db.execute(
                select(InterviewMessage).where(
                    InterviewMessage.idempotency_key == idempotency_key
                )
            )
        ).scalar_one_or_none()
        if existing:
            if (
                existing.interview_id != interview_id
                or existing.question_index != question_index
                or existing.content != answer
            ):
                raise ConflictError(message="幂等键已用于其他答题请求")
            if existing.evaluation_status == "succeeded":
                return {
                    "replay": True,
                    "idempotency_key": idempotency_key,
                    "response": InterviewService._response_from_message(interview, existing),
                }
            if existing.evaluation_status == "evaluating":
                raise ConflictError(
                    message="该答案正在评估中",
                    data=InterviewService._state_data(interview),
                )

        if interview.status == "completed":
            raise ValidationError(message="面试已结束")
        if not interview.position_tag:
            raise ConflictError(
                message="历史面试缺少岗位标签，无法继续作答",
                data=InterviewService._state_data(interview),
            )
        if interview.status != "in_progress" or interview.current_question_index != question_index:
            raise ConflictError(
                message="答题请求与当前面试进度不一致",
                data=InterviewService._state_data(interview),
            )

        expected_version = int(interview.version or 0)
        claim = await db.execute(
            update(Interview)
            .where(
                Interview.id == interview_id,
                Interview.current_question_index == question_index,
                Interview.version == expected_version,
                Interview.status == "in_progress",
            )
            .values(status="evaluating", version=Interview.version + 1)
        )
        if claim.rowcount != 1:
            await db.rollback()
            current = await db.get(Interview, interview_id)
            raise ConflictError(
                message="该题已被其他请求接管",
                data=InterviewService._state_data(current),
            )

        if existing and existing.evaluation_status == "failed":
            existing.evaluation_status = "evaluating"
            existing.score = None
            existing.feedback = None
            candidate = existing
        else:
            candidate = InterviewMessage(
                interview_id=interview_id,
                role="candidate",
                content=answer,
                question_index=question_index,
                idempotency_key=idempotency_key,
                evaluation_status="evaluating",
            )
            db.add(candidate)

        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            current = await db.get(Interview, interview_id)
            raise ConflictError(
                message="该题已经提交",
                data=InterviewService._state_data(current),
            ) from exc
        await db.refresh(candidate)
        return await InterviewService._load_submission_context(
            db=db,
            interview_id=interview_id,
            message_id=candidate.id,
            claimed_version=expected_version + 1,
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def _fallback_report(qa_data: list[dict]) -> dict:
        scores = [float(item["score"]) for item in qa_data]
        average = round(sum(scores) / len(scores), 1) if scores else 0.0
        return {
            "summary": f"本次面试平均得分为 {average}/10，该报告根据已保存的逐题评分生成。",
            "strengths": ["请结合高分题目复盘已掌握的知识点"],
            "weaknesses": ["请优先复盘得分较低的题目"],
            "suggestions": ["对照参考答案和采分点进行针对性练习"],
            "hire_recommendation": "待定",
            "question_scores": [],
        }

    @staticmethod
    async def _mark_submission_failed(db: AsyncSession, submission: dict) -> None:
        await db.rollback()
        await db.execute(
            update(InterviewMessage)
            .where(
                InterviewMessage.id == submission["message_id"],
                InterviewMessage.evaluation_status == "evaluating",
            )
            .values(evaluation_status="failed", score=None, feedback=None)
        )
        await db.execute(
            update(Interview)
            .where(
                Interview.id == submission["interview_id"],
                Interview.current_question_index == submission["question_index"],
                Interview.version == submission["claimed_version"],
                Interview.status == "evaluating",
            )
            .values(status="in_progress", version=Interview.version + 1)
        )
        await db.commit()

    @staticmethod
    async def _get_cached_evaluation(db: AsyncSession, fingerprint: str) -> dict | None:
        cached = await db.scalar(
            select(AnswerEvaluationCache).where(
                AnswerEvaluationCache.fingerprint == fingerprint,
            )
        )
        if not cached:
            return None
        await db.execute(
            update(AnswerEvaluationCache)
            .where(AnswerEvaluationCache.fingerprint == fingerprint)
            .values(hit_count=AnswerEvaluationCache.hit_count + 1)
        )
        await db.commit()
        return {
            **dict(cached.evaluation or {}),
            "score": float(cached.score),
            "evaluation_fingerprint": cached.fingerprint,
            "evaluation_source": "cache",
        }

    @staticmethod
    async def _store_evaluation_cache(
        db: AsyncSession,
        *,
        fingerprint: str,
        question_id: int | None,
        question_revision: int,
        evaluation: dict,
    ) -> bool:
        values = {
            "fingerprint": fingerprint,
            "question_id": question_id,
            "question_revision": question_revision,
            "rubric_version": evaluation.get("rubric_version", RUBRIC_VERSION),
            "prompt_version": evaluation.get("prompt_version", PROMPT_VERSION),
            "model_name": settings.DEEPSEEK_MODEL,
            "score": evaluation["score"],
            "evaluation": evaluation,
            "hit_count": 0,
        }
        # Cache writes are committed independently because the interview workflow
        # intentionally rolls back before its optimistic state transition.
        stmt = (
            pg_insert(AnswerEvaluationCache)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[AnswerEvaluationCache.fingerprint])
            .returning(AnswerEvaluationCache.fingerprint)
        )
        inserted = (await db.execute(stmt)).scalar_one_or_none() is not None
        await db.commit()
        return inserted

    @staticmethod
    async def _acquire_evaluation_lock(fingerprint: str) -> tuple[str, str] | bool | None:
        token = str(uuid.uuid4())
        key = f"answer-evaluation-lock:{fingerprint}"
        try:
            acquired = await redis_client.redis.set(
                key,
                token,
                nx=True,
                ex=settings.ANSWER_EVALUATION_LOCK_TTL_SECONDS,
            )
        except Exception:
            logger.warning("Evaluation cache lock unavailable; continuing without lock")
            return None
        return (key, token) if acquired else False

    @staticmethod
    async def _release_evaluation_lock(lock: tuple[str, str] | bool | None) -> None:
        if not isinstance(lock, tuple):
            return
        key, token = lock
        try:
            await redis_client.redis.eval(
                "if redis.call('get', KEYS[1]) == ARGV[1] then "
                "return redis.call('del', KEYS[1]) else return 0 end",
                1,
                key,
                token,
            )
        except Exception:
            logger.warning("Evaluation cache lock release failed", exc_info=True)

    @staticmethod
    async def _wait_for_cached_evaluation(
        db: AsyncSession,
        fingerprint: str,
        attempts: int | None = None,
    ) -> dict | None:
        attempts = attempts or max(1, settings.ANSWER_EVALUATION_LOCK_WAIT_SECONDS * 4)
        for _ in range(attempts):
            cached = await InterviewService._get_cached_evaluation(db, fingerprint)
            if cached:
                return cached
            await asyncio.sleep(0.25)
        return None

    @staticmethod
    async def _commit_evaluation(
        db: AsyncSession,
        submission: dict,
        evaluation: dict,
        report: dict | None,
    ) -> dict:
        await db.rollback()
        question_index = submission["question_index"]
        next_index = question_index + 1
        is_finished = next_index >= submission["total_questions"]

        advance = await db.execute(
            update(Interview)
            .where(
                Interview.id == submission["interview_id"],
                Interview.current_question_index == question_index,
                Interview.version == submission["claimed_version"],
                Interview.status == "evaluating",
            )
            .values(
                status="completed" if is_finished else "in_progress",
                current_question_index=next_index,
                version=Interview.version + 1,
            )
        )
        if advance.rowcount != 1:
            await db.rollback()
            current = await db.get(Interview, submission["interview_id"])
            raise ConflictError(
                message="面试状态已变更，评分结果未重复写入",
                data=InterviewService._state_data(current),
            )

        message = await db.get(InterviewMessage, submission["message_id"])
        message.score = Decimal(str(evaluation["score"]))
        message.feedback = evaluation["feedback"]
        message.evaluation_status = "succeeded"
        message.evaluation_fingerprint = evaluation.get("evaluation_fingerprint")
        message.evaluation_version = evaluation.get("rubric_version", RUBRIC_VERSION)
        message.evaluation_source = evaluation.get("evaluation_source", "model")
        message.evaluation_details = json.dumps(
            {
                key: value
                for key, value in evaluation.items()
                if key not in {"evaluation_fingerprint", "evaluation_source"}
            },
            ensure_ascii=False,
        )
        await db.flush()

        next_question = None
        if is_finished:
            ranked_scores = (
                select(
                    InterviewMessage.score.label("score"),
                    func.row_number()
                    .over(
                        partition_by=InterviewMessage.question_index,
                        order_by=InterviewMessage.id.asc(),
                    )
                    .label("row_number"),
                )
                .where(
                    InterviewMessage.interview_id == submission["interview_id"],
                    InterviewMessage.role == "candidate",
                    InterviewMessage.score.is_not(None),
                )
                .subquery()
            )
            overall = await db.scalar(
                select(func.avg(ranked_scores.c.score)).where(ranked_scores.c.row_number == 1)
            )
            await db.execute(
                update(Interview)
                .where(Interview.id == submission["interview_id"])
                .values(
                    overall_score=Decimal(str(round(float(overall or 0), 1))),
                    report=json.dumps(report, ensure_ascii=False),
                )
            )
        else:
            next_question = submission["questions"][next_index]["question"]
            db.add(
                InterviewMessage(
                    interview_id=submission["interview_id"],
                    role="interviewer",
                    content=next_question,
                    question_index=next_index,
                )
            )

        await db.commit()
        return {
            "score": float(evaluation["score"]),
            "feedback": evaluation["feedback"],
            "evaluation_details": {
                key: value
                for key, value in evaluation.items()
                if key not in {"evaluation_fingerprint", "evaluation_source"}
            },
            "evaluation_version": evaluation.get("rubric_version", RUBRIC_VERSION),
            "evaluation_source": evaluation.get("evaluation_source", "model"),
            "question_index": question_index,
            "is_finished": is_finished,
            "next_question": next_question,
        }

    @staticmethod
    async def _execute_submission(db: AsyncSession, submission: dict) -> dict:
        if submission.get("replay"):
            return submission["response"]

        question_index = submission["question_index"]
        question = submission["questions"][question_index]
        try:
            rubric_version, prompt_version = scoring_versions(question.get("source"))
            fingerprint = build_evaluation_fingerprint(
                question_id=question.get("bank_id"),
                question_revision=int(question.get("question_revision") or 1),
                question=question["question"],
                answer=submission["answer"],
                reference_answer=question.get("reference_answer"),
                key_points=question.get("key_points"),
                category=question.get("category"),
                question_source=question.get("source", "from_bank"),
                rubric_version=rubric_version,
                prompt_version=prompt_version,
                model_name=settings.DEEPSEEK_MODEL,
            )
            cache_enabled = settings.ANSWER_EVALUATION_CACHE_ENABLED
            evaluation = (
                await InterviewService._get_cached_evaluation(db, fingerprint)
                if cache_enabled
                else None
            )
            if cache_enabled:
                metrics.increment(
                    "answer_evaluation_cache_total",
                    result="hit" if evaluation else "miss",
                    rubric_version=rubric_version,
                )
            lock = None
            if evaluation is None:
                lock = (
                    await InterviewService._acquire_evaluation_lock(fingerprint)
                    if cache_enabled
                    else None
                )
                if lock is False:
                    # Another worker is evaluating this exact answer. Prefer its
                    # validated result over making a second model call.
                    evaluation = await InterviewService._wait_for_cached_evaluation(db, fingerprint)
                    if evaluation is None:
                        lock = await InterviewService._acquire_evaluation_lock(fingerprint)
                if evaluation is None:
                    try:
                        evaluation = await AIService.evaluate_answer(
                            question=question["question"],
                            answer=submission["answer"],
                            resume_context=submission["parsed_resume"],
                            chat_history=submission["chat_history"],
                            reference_answer=question.get("reference_answer"),
                            key_points=question.get("key_points"),
                            category=question.get("category"),
                            question_source=question.get("source", "from_bank"),
                        )
                        evaluation = _legacy_evaluation_payload(
                            evaluation,
                            question.get("source", "from_bank"),
                        )
                        inserted = True
                        if cache_enabled:
                            inserted = await InterviewService._store_evaluation_cache(
                                db,
                                fingerprint=fingerprint,
                                question_id=question.get("bank_id"),
                                question_revision=int(question.get("question_revision") or 1),
                                evaluation=evaluation,
                            )
                        if not inserted:
                            metrics.increment("answer_evaluation_cache_conflict_total")
                            evaluation = await InterviewService._get_cached_evaluation(db, fingerprint) or evaluation
                    finally:
                        await InterviewService._release_evaluation_lock(lock)
            evaluation = _legacy_evaluation_payload(
                evaluation,
                question.get("source", "from_bank"),
            )
            evaluation["evaluation_fingerprint"] = fingerprint
            evaluation.setdefault("evaluation_source", "model")

            report = None
            if question_index + 1 >= submission["total_questions"]:
                qa_data = []
                for index, item in enumerate(submission["questions"]):
                    answer_data = submission["prior_answers"].get(index)
                    if index == question_index:
                        answer_data = {
                            "answer": submission["answer"],
                            "score": evaluation["score"],
                            "feedback": evaluation["feedback"],
                            "evaluation_details": evaluation,
                        }
                    qa_data.append(
                        {
                            "question": item["question"],
                            "answer": answer_data["answer"] if answer_data else "未回答",
                            "score": answer_data["score"] if answer_data else 0,
                            "feedback": answer_data["feedback"] if answer_data else "",
                            "evaluation_details": answer_data.get("evaluation_details") if answer_data else None,
                        }
                    )
                try:
                    report = await AIService.generate_report(
                        parsed_resume=submission["parsed_resume"],
                        target_position=submission["target_position"],
                        questions_and_scores=qa_data,
                    )
                except Exception as exc:
                    logger.error("Report generation failed; using deterministic report: %s", exc)
                    report = InterviewService._fallback_report(qa_data)
                report["question_scores"] = [
                    {
                        "question": item["question"],
                        "score": item["score"],
                        "feedback": item["feedback"],
                        "evaluation_details": item.get("evaluation_details"),
                    }
                    for item in qa_data
                ]

            return await InterviewService._commit_evaluation(db, submission, evaluation, report)
        except asyncio.CancelledError:
            await InterviewService._mark_submission_failed(db, submission)
            raise
        except ConflictError:
            raise
        except Exception as exc:
            await InterviewService._mark_submission_failed(db, submission)
            raise AIOutputError(message="AI 评分失败，请使用原请求重试") from exc

    @staticmethod
    async def submit_answer(
        db: AsyncSession,
        user_id: int,
        interview_id: int,
        question_index: int,
        answer: str,
        idempotency_key: str,
    ) -> Dict:
        submission = await InterviewService.prepare_answer_submission(
            db=db,
            user_id=user_id,
            interview_id=interview_id,
            question_index=question_index,
            answer=answer,
            idempotency_key=idempotency_key,
        )
        return await InterviewService._execute_submission(db, submission)

    @staticmethod
    async def submit_answer_stream(db: AsyncSession, submission: dict):
        try:
            result = await InterviewService._execute_submission(db, submission)
            feedback = result["feedback"]
            for start in range(0, len(feedback), 48):
                event = {
                    "event_id": submission["idempotency_key"],
                    "question_index": result["question_index"],
                    "delta": feedback[start:start + 48],
                }
                yield f"event: feedback_delta\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                await asyncio.sleep(0)
            completed = {"event_id": submission["idempotency_key"], **result}
            yield f"event: evaluation_completed\ndata: {json.dumps(completed, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            detail = getattr(exc, "detail", str(exc))
            event = {"event_id": submission["idempotency_key"], "message": detail}
            yield f"event: error\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

    @staticmethod
    async def get_report(db: AsyncSession, user_id: int, interview_id: int) -> Dict:
        interview = (
            await db.execute(
                select(Interview).where(
                    Interview.id == interview_id,
                    Interview.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not interview:
            raise NotFoundError(message="面试记录不存在")
        if interview.status != "completed":
            raise ValidationError(message="面试尚未完成")

        try:
            report = json.loads(interview.report) if interview.report else {}
        except json.JSONDecodeError:
            report = {}
        return {
            "interview_id": interview.id,
            "overall_score": float(interview.overall_score or 0),
            "total_questions": interview.total_questions,
            "report": report,
        }

    @staticmethod
    async def get_interviews(db: AsyncSession, user_id: int) -> Dict:
        interviews = (
            await db.execute(
                select(Interview)
                .where(Interview.user_id == user_id)
                .order_by(Interview.created_at.desc())
            )
        ).scalars().all()
        items = [
            {
                "interview_id": item.id,
                "position_tag": item.position_tag,
                "target_position": item.target_position,
                "difficulty": item.difficulty,
                "overall_score": float(item.overall_score) if item.overall_score is not None else None,
                "total_questions": item.total_questions,
                "status": item.status,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in interviews
        ]
        return {"total": len(items), "items": items}

    @staticmethod
    async def get_interview_messages(
        db: AsyncSession,
        user_id: int,
        interview_id: int,
    ) -> Dict:
        interview = (
            await db.execute(
                select(Interview).where(
                    Interview.id == interview_id,
                    Interview.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not interview:
            raise NotFoundError(message="面试记录不存在")

        messages = (
            await db.execute(
                select(InterviewMessage)
                .where(InterviewMessage.interview_id == interview_id)
                .order_by(InterviewMessage.id)
            )
        ).scalars().all()
        return {
            "items": [
                {
                    "id": message.id,
                    "role": message.role,
                    "content": message.content,
                    "question_index": message.question_index,
                    "score": float(message.score) if message.score is not None else None,
                    "feedback": message.feedback,
                    "evaluation_status": message.evaluation_status,
                    "evaluation_version": message.evaluation_version,
                    "evaluation_source": message.evaluation_source,
                    "evaluation_details": _safe_json_loads(message.evaluation_details),
                    "created_at": message.created_at.isoformat() if message.created_at else None,
                }
                for message in messages
                if message.evaluation_status != "failed"
            ],
            "total_questions": interview.total_questions,
            "current_question_index": interview.current_question_index,
            "status": interview.status,
        }

    @staticmethod
    async def delete_interview(db: AsyncSession, user_id: int, interview_id: int) -> Dict:
        from sqlalchemy import delete as sql_delete

        interview = (
            await db.execute(
                select(Interview).where(
                    Interview.id == interview_id,
                    Interview.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not interview:
            raise NotFoundError(message="面试记录不存在")
        await db.execute(
            sql_delete(InterviewMessage).where(InterviewMessage.interview_id == interview_id)
        )
        await db.delete(interview)
        await db.commit()
        return {"message": "面试记录已删除"}

    @staticmethod
    async def delete_interview_admin(db: AsyncSession, interview_id: int) -> Dict:
        from sqlalchemy import delete as sql_delete

        interview = await db.get(Interview, interview_id)
        if not interview:
            raise NotFoundError(message="面试记录不存在")
        await db.execute(
            sql_delete(InterviewMessage).where(InterviewMessage.interview_id == interview_id)
        )
        await db.delete(interview)
        await db.commit()
        return {"message": "面试记录已删除"}


interview_service = InterviewService()
