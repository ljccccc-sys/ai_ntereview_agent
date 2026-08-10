import asyncio
import json
import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register all tables on Base.metadata
from app.db.models import Base
from app.exceptions.http_exceptions import AIOutputError, ConflictError
from app.models.interview import Interview
from app.models.interview_message import InterviewMessage
from app.models.answer_evaluation_cache import AnswerEvaluationCache
from app.models.question_bank import QuestionApplicablePosition, QuestionBank
from app.models.resume import Resume
from app.models.user import User
from app.services.client.ai_service import AIService
from app.services.client.interview_service import InterviewService
from app.services.backoffice.question_bank_service import QuestionBankService
from app.services.common.retrieval import build_search_text


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is required for PostgreSQL tests"),
]


@pytest_asyncio.fixture
async def postgres_sessions():
    schema = f"test_interview_{uuid.uuid4().hex}"
    admin_engine = create_async_engine(DATABASE_URL)
    async with admin_engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_async_engine(
        DATABASE_URL,
        connect_args={"server_settings": {"search_path": f"{schema},public"}},
    )
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: Base.metadata.create_all(
                sync_connection,
                checkfirst=False,
            )
        )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield sessions
    finally:
        await engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_submission_advances_once_and_average_is_exact(postgres_sessions, monkeypatch):
    async with postgres_sessions() as db:
        user = User(email=f"test-{uuid.uuid4()}@example.com", hashed_password="test")
        db.add(user)
        await db.flush()
        resume = Resume(
            user_id=user.id,
            status="completed",
            parsed_content=json.dumps({"skills": ["Python"]}),
        )
        db.add(resume)
        await db.flush()
        interview = Interview(
            user_id=user.id,
            resume_id=resume.id,
            position_tag="python_backend",
            target_position="Python backend",
            difficulty="medium",
            total_questions=2,
            current_question_index=0,
            version=0,
            status="in_progress",
            questions_data=[
                {"index": 0, "question": "Q0", "category": "technical"},
                {"index": 1, "question": "Q1", "category": "technical"},
            ],
        )
        db.add(interview)
        await db.flush()
        db.add(InterviewMessage(interview_id=interview.id, role="interviewer", content="Q0", question_index=0))
        await db.commit()
        user_id, interview_id = user.id, interview.id

    async def fake_evaluate(**kwargs):
        await asyncio.sleep(0.05)
        return {"score": 6.0 if kwargs["question"] == "Q0" else 8.0, "feedback": "ok"}

    async def fake_report(**kwargs):
        return {
            "summary": "summary",
            "strengths": ["strength"],
            "weaknesses": ["weakness"],
            "suggestions": ["suggestion"],
            "hire_recommendation": "pending",
            "question_scores": [],
        }

    monkeypatch.setattr(AIService, "evaluate_answer", fake_evaluate)
    monkeypatch.setattr(AIService, "generate_report", fake_report)

    submission_keys = [str(uuid.uuid4()) for _ in range(10)]

    async def submit_once(index):
        async with postgres_sessions() as db:
            return await InterviewService.submit_answer(
                db=db,
                user_id=user_id,
                interview_id=interview_id,
                question_index=0,
                answer="same answer",
                idempotency_key=submission_keys[index],
            )

    outcomes = await asyncio.gather(
        *(submit_once(index) for index in range(10)),
        return_exceptions=True,
    )
    assert sum(isinstance(item, dict) for item in outcomes) == 1
    assert sum(isinstance(item, ConflictError) for item in outcomes) == 9
    winner_index = next(index for index, outcome in enumerate(outcomes) if isinstance(outcome, dict))

    async with postgres_sessions() as db:
        replay = await InterviewService.submit_answer(
            db=db,
            user_id=user_id,
            interview_id=interview_id,
            question_index=0,
            answer="same answer",
            idempotency_key=submission_keys[winner_index],
        )
        assert replay == outcomes[winner_index]

        with pytest.raises(ConflictError):
            await InterviewService.submit_answer(
                db=db,
                user_id=user_id,
                interview_id=interview_id,
                question_index=0,
                answer="changed answer",
                idempotency_key=submission_keys[winner_index],
            )

        with pytest.raises(ConflictError):
            await InterviewService.submit_answer(
                db=db,
                user_id=user_id,
                interview_id=interview_id,
                question_index=99,
                answer="out of order",
                idempotency_key=str(uuid.uuid4()),
            )

    async with postgres_sessions() as db:
        interview = await db.get(Interview, interview_id)
        count = await db.scalar(
            select(func.count(InterviewMessage.id)).where(
                InterviewMessage.interview_id == interview_id,
                InterviewMessage.role == "candidate",
                InterviewMessage.evaluation_status == "succeeded",
            )
        )
        assert interview.current_question_index == 1
        assert count == 1

        await InterviewService.submit_answer(
            db=db,
            user_id=user_id,
            interview_id=interview_id,
            question_index=1,
            answer="second answer",
            idempotency_key=str(uuid.uuid4()),
        )
        await db.refresh(interview)
        assert interview.status == "completed"
        assert float(interview.overall_score) == 7.0


@pytest.mark.asyncio
async def test_failed_submission_recovers_and_retries_with_same_key(
    postgres_sessions,
    monkeypatch,
):
    async with postgres_sessions() as db:
        user = User(email=f"retry-{uuid.uuid4()}@example.com", hashed_password="test")
        db.add(user)
        await db.flush()
        resume = Resume(
            user_id=user.id,
            status="completed",
            parsed_content=json.dumps({"skills": ["Python"]}),
        )
        db.add(resume)
        await db.flush()
        interview = Interview(
            user_id=user.id,
            resume_id=resume.id,
            position_tag="python_backend",
            target_position="Python backend",
            difficulty="medium",
            total_questions=1,
            current_question_index=0,
            version=0,
            status="in_progress",
            questions_data=[
                {"index": 0, "question": "Q0", "category": "technical"},
            ],
        )
        db.add(interview)
        await db.flush()
        db.add(
            InterviewMessage(
                interview_id=interview.id,
                role="interviewer",
                content="Q0",
                question_index=0,
            )
        )
        await db.commit()
        user_id, interview_id = user.id, interview.id

    async def failing_evaluate(**kwargs):
        raise ValueError("model unavailable")

    monkeypatch.setattr(AIService, "evaluate_answer", failing_evaluate)
    idempotency_key = str(uuid.uuid4())
    async with postgres_sessions() as db:
        with pytest.raises(AIOutputError):
            await InterviewService.submit_answer(
                db=db,
                user_id=user_id,
                interview_id=interview_id,
                question_index=0,
                answer="retry answer",
                idempotency_key=idempotency_key,
            )

    async with postgres_sessions() as db:
        interview = await db.get(Interview, interview_id)
        failed_message = (
            await db.execute(
                select(InterviewMessage).where(
                    InterviewMessage.idempotency_key == idempotency_key
                )
            )
        ).scalar_one()
        assert interview.status == "in_progress"
        assert interview.current_question_index == 0
        assert failed_message.evaluation_status == "failed"
        assert failed_message.score is None

    async def successful_evaluate(**kwargs):
        return {"score": 9.0, "feedback": "recovered"}

    async def successful_report(**kwargs):
        return {
            "summary": "summary",
            "strengths": ["strength"],
            "weaknesses": ["weakness"],
            "suggestions": ["suggestion"],
            "hire_recommendation": "pending",
            "question_scores": [],
        }

    monkeypatch.setattr(AIService, "evaluate_answer", successful_evaluate)
    monkeypatch.setattr(AIService, "generate_report", successful_report)
    async with postgres_sessions() as db:
        result = await InterviewService.submit_answer(
            db=db,
            user_id=user_id,
            interview_id=interview_id,
            question_index=0,
            answer="retry answer",
            idempotency_key=idempotency_key,
        )
        assert result["is_finished"] is True
        assert result["score"] == 9.0

        retried_interview = await db.get(Interview, interview_id)
        assert retried_interview.status == "completed"
        assert float(retried_interview.overall_score) == 9.0
        succeeded_message = (
            await db.execute(
                select(InterviewMessage).where(
                    InterviewMessage.idempotency_key == idempotency_key
                )
            )
        ).scalar_one()
        assert succeeded_message.evaluation_status == "succeeded"
        assert float(succeeded_message.score) == 9.0


@pytest.mark.asyncio
async def test_hybrid_retrieval_keeps_position_filter_and_exposes_ranks(
    postgres_sessions,
    monkeypatch,
):
    embedding = [1.0] + [0.0] * 1023
    async with postgres_sessions() as db:
        db.add_all([
            QuestionBank(
                category="technical",
                position_tag="python_backend",
                difficulty="medium",
                question="Explain Python asyncio event loops",
                reference_answer="asyncio schedules coroutine tasks",
                search_text=build_search_text("Python asyncio event loops coroutine"),
                embedding=embedding,
                is_active=True,
            ),
            QuestionBank(
                category="technical",
                position_tag="ai_application",
                difficulty="medium",
                question="Use asyncio in an AI model service",
                reference_answer="model serving",
                search_text=build_search_text("asyncio AI model service"),
                embedding=embedding,
                is_active=True,
            ),
        ])
        await db.commit()

        async def fake_embed(_query):
            return embedding

        monkeypatch.setattr(
            "app.services.backoffice.question_bank_service.embed_text",
            fake_embed,
        )
        results = await QuestionBankService.retrieve_questions(
            query="Python asyncio coroutine",
            db=db,
            k=10,
            position_tag="python_backend",
            min_score=0.0,
            mode="hybrid",
        )

    assert len(results) == 1
    assert results[0]["position_tag"] == "python_backend"
    assert results[0]["retrieval_mode"] == "hybrid"
    assert results[0]["vector_rank"] == 1
    assert results[0]["lexical_rank"] == 1


@pytest.mark.asyncio
async def test_layered_retrieval_only_expands_reviewed_questions(
    postgres_sessions,
    monkeypatch,
):
    embedding = [1.0] + [0.0] * 1023
    async with postgres_sessions() as db:
        primary = QuestionBank(
            category="technical",
            position_tag="python_backend",
            primary_position_tag="python_backend",
            scope="position_specific",
            domain_tag="backend",
            review_status="pending",
            difficulty="medium",
            question="Python primary question",
            search_text="shared backend topic",
            embedding=embedding,
            is_active=True,
        )
        compatible = QuestionBank(
            category="technical",
            position_tag="java_backend",
            primary_position_tag="java_backend",
            scope="position_specific",
            domain_tag="backend",
            review_status="approved",
            difficulty="medium",
            question="Explicitly compatible question",
            search_text="shared backend topic",
            embedding=embedding,
            is_active=True,
        )
        compatible.applicable_positions = [
            QuestionApplicablePosition(
                position_tag="java_backend",
                applicability="primary",
            ),
            QuestionApplicablePosition(
                position_tag="python_backend",
                applicability="compatible",
            ),
        ]
        approved_shared = QuestionBank(
            category="technical",
            position_tag="java_backend",
            primary_position_tag="java_backend",
            scope="domain_shared",
            domain_tag="backend",
            review_status="approved",
            difficulty="medium",
            question="Approved backend shared question",
            search_text="shared backend topic",
            embedding=embedding,
            is_active=True,
        )
        pending_shared = QuestionBank(
            category="technical",
            position_tag="java_backend",
            primary_position_tag="java_backend",
            scope="domain_shared",
            domain_tag="backend",
            review_status="pending",
            difficulty="medium",
            question="Pending backend shared question",
            search_text="shared backend topic",
            embedding=embedding,
            is_active=True,
        )
        approved_general = QuestionBank(
            category="behavioral",
            position_tag="ai_application",
            primary_position_tag="ai_application",
            scope="general",
            domain_tag="general",
            review_status="approved",
            difficulty="medium",
            question="Approved general question",
            search_text="shared backend topic",
            embedding=embedding,
            is_active=True,
        )
        db.add_all([primary, compatible, approved_shared, pending_shared, approved_general])
        await db.commit()

        async def fake_embed(_query):
            return embedding

        monkeypatch.setattr(
            "app.services.backoffice.question_bank_service.embed_text",
            fake_embed,
        )
        results = await QuestionBankService.retrieve_questions(
            query="shared backend topic",
            db=db,
            k=10,
            position_tag="python_backend",
            position_domain="backend",
            min_score=0.0,
            mode="hybrid",
            scope_mode="layered",
        )
        coverage = await QuestionBankService.get_scope_coverage(db)

    assert [item["selection_tier"] for item in results] == [
        "primary",
        "compatible",
        "domain_shared",
        "general",
    ]
    assert all("Pending backend" not in item["question"] for item in results)
    assert coverage["approved_shared"] == 2


@pytest.mark.asyncio
async def test_identical_answer_reuses_versioned_evaluation_cache(postgres_sessions, monkeypatch):
    calls = 0

    async with postgres_sessions() as db:
        user = User(email=f"cache-{uuid.uuid4()}@example.com", hashed_password="test")
        db.add(user)
        await db.flush()
        resume = Resume(
            user_id=user.id,
            status="completed",
            parsed_content=json.dumps({"skills": ["Redis"]}),
        )
        db.add(resume)
        await db.flush()
        interviews = []
        question = {
            "index": 0,
            "question": "Redis persistence?",
            "category": "technical",
            "question_revision": 1,
            "reference_answer": "RDB and AOF",
            "key_points": ["RDB", "AOF"],
        }
        for _ in range(2):
            interview = Interview(
                user_id=user.id,
                resume_id=resume.id,
                position_tag="python_backend",
                target_position="Python backend",
                difficulty="medium",
                total_questions=1,
                current_question_index=0,
                version=0,
                status="in_progress",
                questions_data=[question],
            )
            db.add(interview)
            await db.flush()
            db.add(InterviewMessage(
                interview_id=interview.id,
                role="interviewer",
                content=question["question"],
                question_index=0,
            ))
            interviews.append(interview.id)
        await db.commit()
        user_id = user.id

    async def fake_evaluate(**_kwargs):
        nonlocal calls
        calls += 1
        return {"score": 8.0, "feedback": "correct"}

    async def fake_report(**_kwargs):
        return {
            "summary": "summary",
            "strengths": ["strength"],
            "weaknesses": [],
            "suggestions": [],
            "hire_recommendation": "pending",
            "question_scores": [],
        }

    async def no_lock(_fingerprint):
        return None

    monkeypatch.setattr(AIService, "evaluate_answer", fake_evaluate)
    monkeypatch.setattr(AIService, "generate_report", fake_report)
    monkeypatch.setattr(InterviewService, "_acquire_evaluation_lock", no_lock)

    results = []
    for interview_id in interviews:
        async with postgres_sessions() as db:
            results.append(await InterviewService.submit_answer(
                db=db,
                user_id=user_id,
                interview_id=interview_id,
                question_index=0,
                answer="RDB and AOF",
                idempotency_key=str(uuid.uuid4()),
            ))

    async with postgres_sessions() as db:
        cache_count = await db.scalar(select(func.count()).select_from(AnswerEvaluationCache))

    assert calls == 1
    assert cache_count == 1
    assert results[0]["evaluation_source"] == "model"
    assert results[1]["evaluation_source"] == "cache"
    assert results[0]["score"] == results[1]["score"] == 8.0
