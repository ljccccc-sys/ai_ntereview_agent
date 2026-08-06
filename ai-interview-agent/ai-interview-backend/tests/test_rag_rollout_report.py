from datetime import datetime, timedelta, timezone

from app.scripts.report_rag_rollout import build_preflight, build_rollout_report


NOW = datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc)


def _row(
    interview_id: int,
    mode: str,
    question_ids: list[int],
    *,
    duration_ms: float = 100.0,
    bank_fill_count: int | None = None,
    ai_question_count: int = 0,
    hours_ago: float = 72,
    position_tag: str = "python_backend",
) -> dict:
    return {
        "id": interview_id,
        "position_tag": position_tag,
        "status": "completed",
        "total_questions": len(question_ids) + ai_question_count,
        "created_at": NOW - timedelta(hours=hours_ago),
        "retrieval_metadata": {
            "metadata_schema_version": 2,
            "mode": mode,
            "rollout_percent": 5,
            "rollout_bucket": interview_id % 100,
            "retrieval_duration_ms": duration_ms,
            "effective_scope_mode": "legacy",
            "candidate_count": 20,
            "selected_bank_ids": question_ids,
            "bank_fill_count": (
                len(question_ids) if bank_fill_count is None else bank_fill_count
            ),
            "ai_question_count": ai_question_count,
        },
    }


def _catalog(*question_ids: int, position_tag: str = "python_backend") -> dict:
    return {
        question_id: {
            "id": question_id,
            "position_tag": position_tag,
            "scope": "position_specific",
            "primary_position_tag": position_tag,
            "domain_tag": "backend",
            "review_status": "pending",
        }
        for question_id in question_ids
    }


def _report(rows: list[dict], catalog: dict, **gate_overrides) -> dict:
    return build_rollout_report(
        rows,
        catalog,
        now=NOW,
        window_start=NOW - timedelta(days=7),
        rollout_percent=5,
        gates=gate_overrides,
    )


def test_rollout_report_waits_for_observation_and_hybrid_sample():
    rows = [
        _row(10, "vector", [1, 2], hours_ago=1),
        _row(4, "hybrid", [3, 4], hours_ago=1),
    ]
    report = _report(rows, _catalog(1, 2, 3, 4))

    assert report["status"] == "pending_sample"
    assert report["readiness"]["reasons"] == [
        "minimum_observation_time_not_reached",
        "minimum_hybrid_sample_not_reached",
    ]
    assert report["cohorts"]["hybrid"]["position_leakage_count"] == 0


def test_rollout_report_passes_all_comparison_gates_with_sufficient_sample():
    rows = [
        _row(10, "vector", [1, 2], duration_ms=100),
        _row(4, "hybrid", [3, 4], duration_ms=115),
    ]
    report = _report(
        rows,
        _catalog(1, 2, 3, 4),
        min_observation_hours=48,
        min_hybrid_interviews=1,
    )

    assert report["status"] == "pass"
    assert all(item["status"] == "pass" for item in report["decisions"])
    assert report["cohorts"]["hybrid"]["retrieval_p95_ms"] == 115


def test_rollout_report_requests_immediate_rollback_on_position_leakage():
    rows = [
        _row(10, "vector", [1], hours_ago=1),
        _row(4, "hybrid", [2], hours_ago=1),
    ]
    catalog = {
        **_catalog(1),
        **_catalog(2, position_tag="java_backend"),
    }
    report = _report(rows, catalog)

    assert report["status"] == "rollback"
    leakage_gate = next(
        item for item in report["decisions"] if item["metric"] == "position_leakage"
    )
    assert leakage_gate["hard_rollback"] is True
    assert leakage_gate["status"] == "fail"


def test_rollout_report_rolls_back_when_ready_latency_exceeds_twenty_percent():
    rows = [
        _row(10, "vector", [1], duration_ms=100),
        _row(4, "hybrid", [2], duration_ms=121),
    ]
    report = _report(
        rows,
        _catalog(1, 2),
        min_observation_hours=48,
        min_hybrid_interviews=1,
    )

    assert report["status"] == "rollback"
    latency_gate = next(
        item
        for item in report["decisions"]
        if item["metric"] == "retrieval_p95_latency_increase"
    )
    assert latency_gate["status"] == "fail"
    assert latency_gate["actual"] == 0.21


def test_rollout_preflight_rejects_unexpected_tuned_parameter():
    config = {
        "retrieval_mode": "vector",
        "hybrid_percent": 5,
        "retrieval_version": "hybrid-v3",
        "candidate_factor": 4,
        "rrf_k": 60,
        "vector_weight": 1.0,
        "lexical_weight": 0.1,
        "lexical_min_score": 0.05,
        "scope_mode": "legacy",
    }
    preflight = build_preflight(config, 5)

    assert preflight["status"] == "fail"
    assert next(item for item in preflight["checks"] if item["name"] == "rrf_k") == {
        "name": "rrf_k",
        "passed": False,
        "actual": 60,
        "expected": 5,
    }
