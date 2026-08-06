import json

import pytest

from app.services.backoffice.question_bank_service import QuestionBankService
from app.services.client.ai_service import AIService
from app.services.client import interview_service as interview_service_module
from app.services.client.interview_service import InterviewService
from app.exceptions.http_exceptions import AIOutputError
from app.core.config import settings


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
