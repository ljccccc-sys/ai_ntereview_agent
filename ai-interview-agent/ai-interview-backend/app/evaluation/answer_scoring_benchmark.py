import json
import statistics
from pathlib import Path
from typing import Any


REQUIRED_CASE_FIELDS = {
    "id",
    "question_group",
    "answer_level",
    "expected_rank",
    "question",
    "answer",
    "reference_answer",
    "key_points",
    "category",
    "expected_min",
    "expected_max",
}


def load_benchmark_dataset(path: str | Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    validate_benchmark_dataset(payload)
    return payload


def validate_benchmark_dataset(payload: dict, *, require_comparable: bool = True) -> None:
    if not isinstance(payload, dict) or not payload.get("version"):
        raise ValueError("benchmark dataset requires a version")
    thresholds = payload.get("thresholds")
    if not isinstance(thresholds, dict):
        raise ValueError("benchmark dataset requires thresholds")
    for name in (
        "min_call_success_rate",
        "min_stable_case_rate",
        "min_expected_range_run_rate",
        "min_ordering_pair_rate",
        "max_score_spread",
    ):
        if name not in thresholds:
            raise ValueError(f"missing threshold: {name}")

    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("benchmark dataset requires at least one case")

    seen_ids: set[str] = set()
    group_ranks: dict[str, set[int]] = {}
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"case {index} must be an object")
        missing = REQUIRED_CASE_FIELDS - set(case)
        if missing:
            raise ValueError(f"case {index} missing fields: {sorted(missing)}")
        case_id = str(case["id"])
        if case_id in seen_ids:
            raise ValueError(f"duplicate case id: {case_id}")
        seen_ids.add(case_id)
        expected_min = float(case["expected_min"])
        expected_max = float(case["expected_max"])
        if not 0 <= expected_min <= expected_max <= 10:
            raise ValueError(f"case {case_id} has an invalid expected range")
        if "hard_max" in case and not 0 <= float(case["hard_max"]) <= 10:
            raise ValueError(f"case {case_id} has an invalid hard_max")
        if not isinstance(case["key_points"], list) or not case["key_points"]:
            raise ValueError(f"case {case_id} requires key_points")
        if not all(str(case[field]).strip() for field in ("question", "answer", "reference_answer")):
            raise ValueError(f"case {case_id} contains blank scoring text")
        group = str(case["question_group"])
        group_ranks.setdefault(group, set()).add(int(case["expected_rank"]))

    if require_comparable and not any(len(ranks) > 1 for ranks in group_ranks.values()):
        raise ValueError("benchmark requires comparable answer ranks within a question group")


def _summarize_case(case: dict, runs: list[dict], thresholds: dict) -> dict:
    successful = [run for run in runs if run.get("score") is not None and not run.get("error")]
    scores = [float(run["score"]) for run in successful]
    expected_min = float(case["expected_min"])
    expected_max = float(case["expected_max"])
    hard_max = float(case.get("hard_max", 10))
    spread = max(scores) - min(scores) if scores else None
    in_range_count = sum(expected_min <= score <= expected_max for score in scores)
    cap_violations = sum(score > hard_max for score in scores)
    return {
        "case_id": case["id"],
        "question_group": case["question_group"],
        "answer_level": case["answer_level"],
        "expected_rank": int(case["expected_rank"]),
        "expected_min": expected_min,
        "expected_max": expected_max,
        "hard_max": hard_max,
        "attempted_runs": len(runs),
        "successful_runs": len(successful),
        "scores": scores,
        "mean_score": statistics.fmean(scores) if scores else None,
        "score_stdev": statistics.pstdev(scores) if len(scores) > 1 else (0.0 if scores else None),
        "score_spread": spread,
        "in_range_count": in_range_count,
        "in_range_rate": in_range_count / len(scores) if scores else 0.0,
        "hard_cap_violations": cap_violations,
        "stable": spread is not None and spread <= float(thresholds["max_score_spread"]),
        "runs": runs,
    }


def aggregate_benchmark_results(dataset: dict, raw_results: dict[str, list[dict]]) -> dict:
    validate_benchmark_dataset(dataset, require_comparable=False)
    thresholds = dataset["thresholds"]
    cases = [
        _summarize_case(case, raw_results.get(case["id"], []), thresholds)
        for case in dataset["cases"]
    ]

    attempted_runs = sum(case["attempted_runs"] for case in cases)
    successful_runs = sum(case["successful_runs"] for case in cases)
    in_range_runs = sum(case["in_range_count"] for case in cases)
    stable_cases = sum(case["stable"] for case in cases)
    hard_cap_violations = sum(case["hard_cap_violations"] for case in cases)

    comparable_pairs = 0
    correctly_ordered_pairs = 0
    ordering_failures = []
    groups: dict[str, list[dict]] = {}
    for case in cases:
        groups.setdefault(case["question_group"], []).append(case)
    for group, group_cases in groups.items():
        for left_index, left in enumerate(group_cases):
            for right in group_cases[left_index + 1:]:
                if left["expected_rank"] == right["expected_rank"]:
                    continue
                if left["mean_score"] is None or right["mean_score"] is None:
                    continue
                higher, lower = (
                    (left, right)
                    if left["expected_rank"] > right["expected_rank"]
                    else (right, left)
                )
                comparable_pairs += 1
                if higher["mean_score"] > lower["mean_score"]:
                    correctly_ordered_pairs += 1
                else:
                    ordering_failures.append({
                        "question_group": group,
                        "higher_case": higher["case_id"],
                        "higher_mean": higher["mean_score"],
                        "lower_case": lower["case_id"],
                        "lower_mean": lower["mean_score"],
                    })

    metrics = {
        "case_count": len(cases),
        "attempted_runs": attempted_runs,
        "successful_runs": successful_runs,
        "call_success_rate": successful_runs / attempted_runs if attempted_runs else 0.0,
        "stable_cases": stable_cases,
        "stable_case_rate": stable_cases / len(cases) if cases else 0.0,
        "expected_range_run_rate": in_range_runs / successful_runs if successful_runs else 0.0,
        "comparable_ordering_pairs": comparable_pairs,
        "correctly_ordered_pairs": correctly_ordered_pairs,
        "ordering_pair_rate": correctly_ordered_pairs / comparable_pairs if comparable_pairs else 0.0,
        "hard_cap_violations": hard_cap_violations,
    }
    gates = {
        "call_success": metrics["call_success_rate"] >= float(thresholds["min_call_success_rate"]),
        "stability": metrics["stable_case_rate"] >= float(thresholds["min_stable_case_rate"]),
        "expected_range": metrics["expected_range_run_rate"] >= float(thresholds["min_expected_range_run_rate"]),
        "ordering": metrics["ordering_pair_rate"] >= float(thresholds["min_ordering_pair_rate"]),
        "hard_caps": hard_cap_violations == 0,
    }
    return {
        "dataset_version": dataset["version"],
        "thresholds": thresholds,
        "metrics": metrics,
        "quality_gates": gates,
        "passed": all(gates.values()),
        "ordering_failures": ordering_failures,
        "cases": cases,
    }


def benchmark_markdown(report: dict) -> str:
    metrics = report["metrics"]
    lines = [
        f"# Answer Scoring Benchmark {report['dataset_version']}",
        "",
        f"Overall: {'PASS' if report['passed'] else 'FAIL'}",
        "",
        "| Metric | Result |",
        "| --- | ---: |",
        f"| Cases | {metrics['case_count']} |",
        f"| Successful calls | {metrics['successful_runs']}/{metrics['attempted_runs']} |",
        f"| Stable cases | {metrics['stable_cases']}/{metrics['case_count']} ({metrics['stable_case_rate']:.1%}) |",
        f"| Expected-range runs | {metrics['expected_range_run_rate']:.1%} |",
        f"| Correct ordering pairs | {metrics['correctly_ordered_pairs']}/{metrics['comparable_ordering_pairs']} ({metrics['ordering_pair_rate']:.1%}) |",
        f"| Hard-cap violations | {metrics['hard_cap_violations']} |",
        "",
        "| Case | Level | Scores | Mean | Spread | In range | Stable |",
        "| --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for case in report["cases"]:
        scores = ", ".join(f"{score:.1f}" for score in case["scores"]) or "ERROR"
        mean = f"{case['mean_score']:.2f}" if case["mean_score"] is not None else "-"
        spread = f"{case['score_spread']:.2f}" if case["score_spread"] is not None else "-"
        lines.append(
            f"| {case['case_id']} | {case['answer_level']} | {scores} | {mean} | {spread} | "
            f"{case['in_range_rate']:.1%} | {'yes' if case['stable'] else 'no'} |"
        )
    return "\n".join(lines) + "\n"
