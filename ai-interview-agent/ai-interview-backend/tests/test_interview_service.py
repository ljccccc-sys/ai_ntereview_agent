import json

import pytest

from app.services.backoffice.question_bank_service import QuestionBankService
from app.services.client.ai_service import AIService
from app.services.client.interview_service import InterviewService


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
