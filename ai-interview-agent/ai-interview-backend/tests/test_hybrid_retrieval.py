from pathlib import Path

import pytest

from app.evaluation.rag import aggregate_results, evaluate_case, load_and_expand_dataset
from app.services.client.interview_blueprint import InterviewBlueprint
from app.services.common.retrieval import reciprocal_rank_fusion, resolve_retrieval_mode


def _item(item_id: int, **kwargs) -> dict:
    return {
        "id": item_id,
        "question": f"Question {item_id}",
        "category": "technical",
        "difficulty": "medium",
        "position_tag": "python_backend",
        "use_count": 0,
        **kwargs,
    }


def test_rrf_rewards_dual_hits_and_preserves_diagnostics():
    vector = [_item(1, vector_score=0.95), _item(3, vector_score=0.8)]
    lexical = [_item(2, lexical_score=0.9), _item(3, lexical_score=0.7)]
    results = reciprocal_rank_fusion(vector, lexical, limit=3)

    assert results[0]["id"] == 3
    assert results[0]["match_reasons"] == ["semantic", "keyword"]
    assert results[0]["vector_rank"] == 2
    assert results[0]["lexical_rank"] == 2
    assert {item["id"] for item in results} == {1, 2, 3}


def test_rrf_recent_question_penalty_changes_order():
    vector = [_item(1, vector_score=0.9), _item(2, vector_score=0.8)]
    lexical = [_item(1, lexical_score=0.9), _item(2, lexical_score=0.8)]
    results = reciprocal_rank_fusion(
        vector,
        lexical,
        limit=2,
        recent_ids={1},
        recent_penalty=0.1,
    )
    assert [item["id"] for item in results] == [2, 1]
    assert "recent_penalty" in results[1]["match_reasons"]


def test_rollout_mode_is_stable_and_bounded():
    assert resolve_retrieval_mode("hybrid", 0, 99) == "hybrid"
    assert resolve_retrieval_mode("vector", 10, 5) == "hybrid"
    assert resolve_retrieval_mode("vector", 10, 15) == "vector"
    assert resolve_retrieval_mode("vector", 200, 155) == "hybrid"
    assert resolve_retrieval_mode("vector", -5, 0) == "vector"


def test_blueprint_selects_quotas_and_leaves_missing_categories_for_ai():
    blueprint = InterviewBlueprint.build(5, "medium")
    candidates = [
        _item(1, category="technical", difficulty="easy"),
        _item(2, category="technical", difficulty="medium"),
        _item(3, category="project", difficulty="medium"),
        _item(4, category="system_design", difficulty="hard"),
        _item(5, category="technical", difficulty="hard"),
    ]
    selected = blueprint.select_candidates(candidates)

    assert blueprint.category_counts == {
        "behavioral": 1,
        "project": 1,
        "technical": 2,
        "system_design": 1,
    }
    assert len(selected) == 4
    assert {item["category"] for item in selected} == {"project", "technical", "system_design"}

    complete = [
        {"category": "self-intro"},
        {"category": "project"},
        {"category": "technical"},
        {"category": "coding"},
        {"category": "system-design"},
    ]
    blueprint.validate_questions(complete)


def test_rag_dataset_has_locked_distribution_and_metrics():
    dataset = Path(__file__).parents[1] / "evaluations" / "rag_cases.json"
    _, cases = load_and_expand_dataset(dataset)
    assert len(cases) == 100
    assert sum(case["split"] == "tuning" for case in cases) == 60
    assert sum(case["split"] == "acceptance" for case in cases) == 40

    case = cases[0]
    result = evaluate_case(case, [
        _item(1, question="unrelated question"),
        _item(2, question="Python asyncio 协程与事件循环"),
    ])
    metrics = aggregate_results([result])
    assert metrics["recall_at_5"] == 1.0
    assert metrics["mrr"] == 0.5
    assert metrics["position_leakage_rate"] == 0.0


def test_question_scope_dataset_has_java_and_locked_distribution():
    dataset = Path(__file__).parents[1] / "evaluations" / "question_scope_cases.json"
    _, cases = load_and_expand_dataset(dataset)
    assert len(cases) == 50
    assert sum(case["split"] == "tuning" for case in cases) == 30
    assert sum(case["split"] == "acceptance" for case in cases) == 20
    assert {case["position_tag"] for case in cases} == {"java_backend"}
    assert all(case["position_domain"] == "backend" for case in cases)


def test_blueprint_rejects_wrong_category_distribution():
    blueprint = InterviewBlueprint.build(3, "easy")
    with pytest.raises(ValueError, match="blueprint"):
        blueprint.validate_questions([
            {"category": "technical"},
            {"category": "technical"},
            {"category": "project"},
        ])
