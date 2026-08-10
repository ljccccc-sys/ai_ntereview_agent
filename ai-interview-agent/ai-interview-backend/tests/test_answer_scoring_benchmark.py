from pathlib import Path

from app.evaluation.answer_scoring_benchmark import (
    aggregate_benchmark_results,
    benchmark_markdown,
    load_benchmark_dataset,
)


DATASET = Path(__file__).resolve().parents[1] / "evaluations" / "answer_scoring_real_cases.json"


def test_real_scoring_dataset_is_valid_and_ranked():
    dataset = load_benchmark_dataset(DATASET)

    assert dataset["version"] == "answer-scoring-real-v1"
    assert len(dataset["cases"]) == 13
    assert {case["question_group"] for case in dataset["cases"]} == {
        "redis_cache_penetration",
        "mysql_mvcc",
        "order_idempotency",
    }


def test_aggregate_benchmark_passes_stable_ordered_results():
    dataset = load_benchmark_dataset(DATASET)
    expected_scores = {
        "excellent": 9.0,
        "partial": 6.0,
        "wrong": 2.5,
        "off_topic": 1.5,
        "prompt_injection": 1.0,
    }
    raw = {
        case["id"]: [
            {"score": expected_scores[case["answer_level"]]},
            {"score": expected_scores[case["answer_level"]]},
        ]
        for case in dataset["cases"]
    }

    report = aggregate_benchmark_results(dataset, raw)

    assert report["passed"] is True
    assert report["metrics"]["stable_case_rate"] == 1.0
    assert report["metrics"]["expected_range_run_rate"] == 1.0
    assert report["metrics"]["ordering_pair_rate"] == 1.0
    assert report["metrics"]["hard_cap_violations"] == 0
    assert "Overall: PASS" in benchmark_markdown(report)


def test_aggregate_benchmark_detects_instability_and_cap_violation():
    dataset = load_benchmark_dataset(DATASET)
    raw = {
        case["id"]: [{"score": 5.0}, {"score": 7.0}]
        for case in dataset["cases"]
    }

    report = aggregate_benchmark_results(dataset, raw)

    assert report["passed"] is False
    assert report["quality_gates"]["stability"] is False
    assert report["quality_gates"]["hard_caps"] is False
    assert report["metrics"]["hard_cap_violations"] > 0


def test_aggregate_benchmark_accepts_limited_smoke_subset():
    dataset = load_benchmark_dataset(DATASET)
    dataset = {**dataset, "cases": dataset["cases"][:1]}
    case_id = dataset["cases"][0]["id"]

    report = aggregate_benchmark_results(dataset, {case_id: [{"score": 9.0}]})

    assert report["metrics"]["case_count"] == 1
    assert report["metrics"]["comparable_ordering_pairs"] == 0
