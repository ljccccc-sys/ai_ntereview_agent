import json

import pytest

from app.services.backoffice.question_bank_service import QuestionBankService
from app.services.client.ai_service import AIService
from app.services.client import interview_service as interview_service_module
from app.services.client.interview_service import InterviewService
from app.exceptions.http_exceptions import AIOutputError
from app.core.config import settings
from app.schemas.client.ai_outputs import QuestionSet


@pytest.mark.asyncio
async def test_rag_uses_machine_tag_and_deterministic_fallback(monkeypatch):
    calls = []
    candidates = [
        {
            "id": index,
            "category": "technical",
            "question": f"Question {index}",
            "reference_answer": f"Answer {index}",
            "key_points": [f"Point {index}"],
        }
        for index in range(1, 4)
    ]

    async def fake_retrieve(**kwargs):
        calls.append(kwargs)
        return candidates

    async def invalid_selection(**kwargs):
        raise ValueError("invalid model output")

    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)
    monkeypatch.setattr(AIService, "select_and_adapt_questions", invalid_selection)
    result = await InterviewService._generate_questions_with_rag(
        db=object(),
        parsed_resume={"skills": ["Python"]},
        position_tag="python_backend",
        target_position="Python 后端开发工程师",
        difficulty="medium",
        total_questions=2,
    )

    assert calls[0]["position_tag"] == "python_backend"
    assert [item["bank_id"] for item in result] == [1, 2]
    assert all(item["source"] == "from_bank" for item in result)


def test_bank_question_text_cannot_be_rewritten_by_model():
    question_set = QuestionSet.model_validate([
        {
            "index": 0,
            "question": "Model-generated rewrite that is not in the bank",
            "category": "technical",
            "bank_id": 7,
            "source": "from_bank",
        }
    ])

    questions = AIService._validated_questions(
        question_set,
        candidates=[
            {
                "id": 7,
                "question": "Exact question stored in the bank",
                "reference_answer": "Bank answer",
                "key_points": ["Bank point"],
            }
        ],
    )

    assert questions[0]["question"] == "Exact question stored in the bank"
    assert questions[0]["reference_answer"] == "Bank answer"


@pytest.mark.asyncio
async def test_legacy_selection_blocks_ai_questions_when_fallback_is_disabled(monkeypatch):
    async def fake_retrieve(**kwargs):
        return [
            {
                "id": 1,
                "category": "technical",
                "difficulty": "medium",
                "question": "Only bank question",
            }
        ]

    monkeypatch.setattr(settings, "QUESTION_SCOPE_MODE", "legacy")
    monkeypatch.setattr(settings, "AI_QUESTION_FALLBACK_ENABLED", False)
    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)

    with pytest.raises(AIOutputError, match="最多 0 道 AI 补题限制"):
        await InterviewService._generate_questions_with_rag(
            db=object(),
            parsed_resume={"skills": ["Python"]},
            position_tag="python_backend",
            target_position="Python 后端开发工程师",
            difficulty="medium",
            total_questions=2,
        )


@pytest.mark.asyncio
async def test_position_shortage_uses_general_bank_questions_before_ai_fallback(monkeypatch):
    calls = []
    position_questions = [
        {
            "id": 1,
            "category": "behavioral",
            "difficulty": "easy",
            "question": "Introduce your AI application experience",
        },
        {
            "id": 2,
            "category": "project",
            "difficulty": "medium",
            "question": "Describe an AI project you delivered",
        },
        {
            "id": 3,
            "category": "technical",
            "difficulty": "medium",
            "question": "Explain RAG retrieval",
        },
        {
            "id": 4,
            "category": "system_design",
            "difficulty": "medium",
            "question": "Design an AI application service",
        },
    ]
    general_questions = [
        {
            "id": 5,
            "category": "technical",
            "difficulty": "medium",
            "question": "How does Redis cache expiration work?",
            "reference_answer": "TTL and expiration policies.",
            "key_points": ["TTL", "expiration"],
        },
        {
            "id": 6,
            "category": "technical",
            "difficulty": "hard",
            "question": "How do MySQL indexes improve query performance?",
            "reference_answer": "Indexes reduce scanned rows.",
            "key_points": ["B+ tree", "query plan"],
        },
    ]

    async def fake_retrieve(**kwargs):
        calls.append(kwargs)
        return position_questions if kwargs["position_tag"] else general_questions

    async def invalid_selection(**kwargs):
        raise ValueError("use deterministic candidates")

    monkeypatch.setattr(settings, "GENERAL_QUESTION_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "AI_QUESTION_FALLBACK_ENABLED", False)
    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)
    monkeypatch.setattr(AIService, "select_and_adapt_questions", invalid_selection)

    questions, metadata = await InterviewService._generate_questions_with_rag(
        db=object(),
        parsed_resume={"skills": ["Python", "FastAPI"]},
        position_tag="ai_application",
        target_position="AI application developer",
        difficulty="medium",
        total_questions=5,
        return_metadata=True,
    )

    assert len(calls) == 2
    assert calls[0]["position_tag"] == "ai_application"
    assert calls[1]["position_tag"] is None
    assert calls[1]["category"] == "technical"
    assert "Redis" in calls[1]["query"]
    assert [item["bank_id"] for item in questions] == [1, 2, 3, 6, 4]
    assert metadata["general_fallback_selected_ids"] == [6]
    assert metadata["ai_question_count"] == 0


@pytest.mark.asyncio
async def test_enabled_fallback_is_marked_and_persists_server_generation_basis(monkeypatch):
    seed = {
        "id": 1,
        "category": "technical",
        "difficulty": "medium",
        "question": "Explain transactions",
        "reference_answer": "Atomic units of work.",
        "key_points": ["atomicity"],
    }

    async def fake_retrieve(**_kwargs):
        return [seed]

    async def fake_generate_with_seeds(**_kwargs):
        return [
            {
                "index": 0,
                "question": seed["question"],
                "category": "technical",
                "bank_id": 1,
                "reference_answer": seed["reference_answer"],
                "key_points": seed["key_points"],
                "source": "from_bank",
            },
            {
                "index": 1,
                "question": "Explain idempotency",
                "category": "technical",
                "bank_id": None,
                "reference_answer": "Repeated requests have the same effect.",
                "key_points": ["idempotency key", "deduplication"],
                "source": "ai_fallback",
            },
        ]

    monkeypatch.setattr(settings, "AI_QUESTION_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "AI_QUESTION_MAX_RATIO", 0.1)
    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)
    monkeypatch.setattr(AIService, "generate_with_seeds", fake_generate_with_seeds)

    questions, metadata = await InterviewService._generate_questions_with_rag(
        db=object(),
        parsed_resume={"skills": ["Python", "PostgreSQL"], "private": "not persisted"},
        position_tag="python_backend",
        target_position="Python 后端开发工程师",
        difficulty="medium",
        total_questions=2,
        return_metadata=True,
    )

    assert questions[0]["source"] == "from_bank"
    assert "generation_basis" not in questions[0]
    assert questions[1]["source"] == "ai_fallback"
    assert questions[1]["generation_basis"]["strategy"] == "seeded_blueprint_gap"
    assert questions[1]["generation_basis"]["seed_bank_ids"] == [1]
    assert questions[1]["generation_basis"]["resume_skill_signals"] == ["Python", "PostgreSQL"]
    assert "private" not in questions[1]["generation_basis"]
    assert metadata["ai_question_count"] == 1


@pytest.mark.asyncio
async def test_rag_persists_rollout_cohort_and_primary_retrieval_duration(monkeypatch):
    candidates = [
        {
            "id": index,
            "category": "technical",
            "question": f"Question {index}",
            "reference_answer": f"Answer {index}",
            "key_points": [f"Point {index}"],
        }
        for index in range(1, 4)
    ]

    async def fake_retrieve(**kwargs):
        assert kwargs["mode"] == "hybrid"
        return candidates

    async def invalid_selection(**kwargs):
        raise ValueError("use deterministic candidates")

    clock = iter([10.0, 10.0125])
    monkeypatch.setattr(settings, "RAG_RETRIEVAL_MODE", "vector")
    monkeypatch.setattr(settings, "RAG_HYBRID_PERCENT", 5)
    monkeypatch.setattr(settings, "RAG_RECENT_INTERVIEWS", 0)
    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)
    monkeypatch.setattr(AIService, "select_and_adapt_questions", invalid_selection)
    monkeypatch.setattr(interview_service_module.time, "perf_counter", lambda: next(clock))

    _, metadata = await InterviewService._generate_questions_with_rag(
        db=object(),
        parsed_resume={"skills": ["Python"]},
        position_tag="python_backend",
        target_position="Python 后端开发工程师",
        difficulty="medium",
        total_questions=2,
        user_id=104,
        return_metadata=True,
    )

    assert metadata["metadata_schema_version"] == 2
    assert metadata["mode"] == "hybrid"
    assert metadata["rollout_percent"] == 5
    assert metadata["rollout_bucket"] == 4
    assert metadata["retrieval_duration_ms"] == 12.5


@pytest.mark.asyncio
async def test_sse_replays_validated_feedback_only():
    submission = {
        "replay": True,
        "idempotency_key": "00000000-0000-0000-0000-000000000001",
        "response": {
            "score": 8.0,
            "feedback": "Validated feedback",
            "question_index": 0,
            "is_finished": False,
            "next_question": "Next question",
        },
    }
    chunks = [chunk async for chunk in InterviewService.submit_answer_stream(None, submission)]
    stream = "".join(chunks)
    assert "event: feedback_delta" in stream
    assert "event: evaluation_completed" in stream
    assert "Validated feedback" in stream
    assert '"score": 8.0' in stream


def test_deterministic_report_uses_real_average():
    report = InterviewService._fallback_report([
        {"score": 6.0},
        {"score": 8.0},
    ])
    assert "7.0/10" in report["summary"]
    assert report["hire_recommendation"] == "待定"


@pytest.mark.asyncio
async def test_layered_selection_blocks_more_than_one_ai_question(monkeypatch):
    candidates = [
        {
            "id": 1,
            "category": "technical",
            "difficulty": "medium",
            "question": "Technical question",
        },
        {
            "id": 2,
            "category": "project",
            "difficulty": "medium",
            "question": "Project question",
        },
    ]

    async def fake_retrieve(**kwargs):
        return candidates

    monkeypatch.setattr(settings, "QUESTION_SCOPE_MODE", "layered")
    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)

    with pytest.raises(AIOutputError, match="AI 补题限制"):
        await InterviewService._generate_questions_with_rag(
            db=object(),
            parsed_resume={"skills": ["Python"]},
            position_tag="python_backend",
            target_position="Python 后端开发工程师",
            difficulty="medium",
            total_questions=5,
        )


@pytest.mark.asyncio
async def test_shadow_mode_records_layered_comparison_but_uses_legacy(monkeypatch):
    calls = []

    async def fake_retrieve(**kwargs):
        calls.append(kwargs["scope_mode"])
        return [
            {
                "id": 1,
                "category": "technical",
                "difficulty": "medium",
                "question": "Question 1",
                "selection_tier": "primary",
            },
            {
                "id": 2,
                "category": "technical",
                "difficulty": "medium",
                "question": "Question 2",
                "selection_tier": "domain_shared" if kwargs["scope_mode"] == "layered" else "primary",
            },
        ]

    async def invalid_selection(**kwargs):
        raise ValueError("use deterministic candidates")

    monkeypatch.setattr(settings, "QUESTION_SCOPE_MODE", "shadow")
    monkeypatch.setattr(QuestionBankService, "retrieve_questions", fake_retrieve)
    monkeypatch.setattr(AIService, "select_and_adapt_questions", invalid_selection)

    questions, metadata = await InterviewService._generate_questions_with_rag(
        db=object(),
        parsed_resume={"skills": ["Python"]},
        position_tag="python_backend",
        target_position="Python 后端开发工程师",
        difficulty="medium",
        total_questions=2,
        return_metadata=True,
    )

    assert calls == ["legacy", "layered"]
    assert [item["bank_id"] for item in questions] == [1, 2]
    assert metadata["effective_scope_mode"] == "legacy"
    assert metadata["shadow"]["would_start"] is True
