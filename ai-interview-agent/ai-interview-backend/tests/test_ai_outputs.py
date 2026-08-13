import json

import pytest
from pydantic import ValidationError

from app.schemas.client.ai_outputs import AnswerEvaluation, AnswerEvaluationDraft, QuestionSet
from app.services.client.ai_service import AIService


def _question(bank_id=1, question="What is asyncio?"):
    return {
        "index": 0,
        "question": question,
        "category": "technical",
        "bank_id": bank_id,
        "source": "from_bank",
    }


def test_question_set_rejects_wrong_count_and_duplicates():
    with pytest.raises(ValidationError):
        QuestionSet.model_validate([_question()], context={"expected_count": 2})

    duplicate = [_question(question=" Same question "), _question(bank_id=2, question="samequestion")]
    duplicate[1]["index"] = 1
    with pytest.raises(ValidationError):
        QuestionSet.model_validate(duplicate, context={"expected_count": 2})


def test_ai_fallback_requires_scoring_basis_and_rejects_model_provenance():
    fallback = {
        "index": 0,
        "question": "Design a rate limiter",
        "category": "system-design",
        "bank_id": None,
        "source": "ai_fallback",
    }
    with pytest.raises(ValidationError):
        QuestionSet.model_validate([fallback])

    with pytest.raises(ValidationError):
        QuestionSet.model_validate([{
            **fallback,
            "reference_answer": "Use token bucket or leaky bucket.",
            "key_points": ["algorithm", "distributed state"],
            "generation_basis": {"model": "untrusted"},
        }])


def test_answer_evaluation_enforces_score_range():
    with pytest.raises(ValidationError):
        AnswerEvaluation.model_validate({"score": 11, "feedback": "invalid"})


@pytest.mark.asyncio
async def test_structured_call_repairs_once(monkeypatch):
    responses = iter([
        '{"score": 12, "feedback": "invalid"}',
        '{"score": 8.5, "feedback": "clear and correct"}',
    ])

    async def fake_chat(messages, temperature=0.7):
        return next(responses)

    monkeypatch.setattr(AIService, "_chat", fake_chat)
    result = await AIService._structured_call([], AnswerEvaluation, temperature=0.3)
    assert result.score == 8.5


@pytest.mark.asyncio
async def test_bank_id_is_repaired_and_database_fields_are_restored(monkeypatch):
    responses = iter([
        json.dumps([_question(bank_id=999)]),
        json.dumps([_question(bank_id=1)]),
    ])

    async def fake_chat(messages, temperature=0.7):
        return next(responses)

    monkeypatch.setattr(AIService, "_chat", fake_chat)
    candidates = [{
        "id": 1,
        "question": "What is asyncio?",
        "category": "technical",
        "reference_answer": "Database answer",
        "key_points": ["event loop"],
    }]
    result = await AIService.select_and_adapt_questions(
        candidates=candidates,
        parsed_resume={},
        target_position="Python backend",
        difficulty="medium",
        target_n=1,
    )
    assert result[0]["bank_id"] == 1
    assert result[0]["reference_answer"] == "Database answer"
    assert result[0]["key_points"] == ["event loop"]


@pytest.mark.asyncio
async def test_answer_evaluation_uses_zero_temperature_and_deterministic_total(monkeypatch):
    captured = {}

    async def fake_structured_call(messages, schema, temperature, **_kwargs):
        captured["messages"] = messages
        captured["schema"] = schema
        captured["temperature"] = temperature
        return AnswerEvaluationDraft.model_validate({
            "dimensions": {
                "correctness": 8,
                "completeness": 7,
                "relevance": 8,
                "clarity": 7,
            },
            "feedback": "solid answer",
            "covered_key_points": ["event loop"],
            "missing_key_points": [],
            "evidence": ["mentions the event loop"],
            "confidence": 0.9,
            "follow_up": False,
        })

    monkeypatch.setattr(AIService, "_structured_call", fake_structured_call)
    result = await AIService.evaluate_answer(
        question="What is asyncio?",
        answer="It uses an event loop for cooperative concurrency.",
        resume_context={"education": "must not affect scoring"},
        chat_history=[{"role": "candidate", "content": "history"}],
        reference_answer="Asyncio is an event-loop based concurrency framework.",
        key_points=["event loop"],
        category="technical",
    )

    assert captured["schema"] is AnswerEvaluationDraft
    assert captured["temperature"] == 0.0
    assert result["score"] == 7.5
    assert "must not affect scoring" not in str(captured["messages"])
