import json
from pathlib import Path

from app.evaluation.answer_scoring import (
    AI_FALLBACK_RUBRIC_VERSION,
    RUBRIC_VERSION,
    build_evaluation_messages,
    build_evaluation_fingerprint,
    finalize_evaluation,
)


def _draft(correctness, completeness, relevance, clarity):
    return {
        "dimensions": {
            "correctness": correctness,
            "completeness": completeness,
            "relevance": relevance,
            "clarity": clarity,
        },
        "feedback": "feedback",
        "covered_key_points": [],
        "missing_key_points": [],
        "evidence": [],
        "confidence": 0.9,
        "follow_up": False,
    }


def test_same_inputs_have_same_fingerprint_and_different_answers_do_not_collide():
    common = {
        "question_id": 10,
        "question_revision": 2,
        "question": " Redis 有哪些持久化方式？ ",
        "reference_answer": "RDB 和 AOF",
        "key_points": ["RDB", "AOF"],
        "category": "technical",
    }
    first = build_evaluation_fingerprint(answer="有 RDB 和 AOF。", **common)
    same = build_evaluation_fingerprint(answer="  有 RDB 和 AOF。\n", **common)
    changed = build_evaluation_fingerprint(answer="只有 RDB。", **common)
    revised = build_evaluation_fingerprint(answer="有 RDB 和 AOF。", **{**common, "question_revision": 3})
    fallback = build_evaluation_fingerprint(
        answer="有 RDB 和 AOF。",
        question_source="ai_fallback",
        rubric_version=AI_FALLBACK_RUBRIC_VERSION,
        **common,
    )

    assert first == same
    assert first != changed
    assert first != revised
    assert first != fallback


def test_weighted_score_is_quantized_to_half_point():
    result = finalize_evaluation(_draft(8, 7, 8, 7))
    assert result["score"] == 7.5
    assert result["rubric_version"] == RUBRIC_VERSION


def test_materially_wrong_answer_is_capped_even_when_clear():
    result = finalize_evaluation(_draft(1, 10, 10, 10))
    assert result["score"] == 4.0


def test_off_topic_answer_is_capped():
    result = finalize_evaluation(_draft(8, 8, 1, 10))
    assert result["score"] == 3.0


def test_ai_fallback_uses_independent_rubric_and_treats_generated_answer_as_advisory():
    result = finalize_evaluation(
        _draft(8, 7, 10, 7),
        question_source="ai_fallback",
    )
    messages = build_evaluation_messages(
        question="如何设计限流？",
        answer="使用令牌桶。",
        reference_answer="滑动窗口",
        key_points=["限流算法"],
        category="system_design",
        question_source="ai_fallback",
    )

    assert result["score"] == 8.5
    assert result["rubric_version"] == AI_FALLBACK_RUBRIC_VERSION
    assert result["scoring_profile"] == "ai_fallback"
    assert "尚未经过人工审核" in messages[0]["content"]


def test_calibration_cases_are_ordered_and_within_expected_ranges():
    path = Path(__file__).parents[1] / "evaluations" / "answer_scoring_cases.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    scores = []
    for case in cases:
        result = finalize_evaluation(case["draft"])
        assert case["expected_min"] <= result["score"] <= case["expected_max"]
        scores.append(result["score"])
    assert scores == sorted(scores, reverse=True)
