import argparse
import asyncio
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import async_session
from app.models.interview import Interview
from app.models.question_bank import QuestionApplicablePosition, QuestionBank
from app.models.question_feedback import QuestionFeedback


DEFAULT_GATES = {
    "min_observation_hours": 48.0,
    "min_hybrid_interviews": 30,
    "max_latency_increase_ratio": 0.20,
    "max_ai_rate_increase": 0.05,
}

EXPECTED_HYBRID_CONFIG = {
    "retrieval_version": "hybrid-v3",
    "candidate_factor": 4,
    "rrf_k": 5,
    "vector_weight": 1.0,
    "lexical_weight": 0.1,
    "lexical_min_score": 0.05,
    "scope_mode": "legacy",
}


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ratio(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * 0.95) - 1)
    return round(ordered[index], 3)


def build_preflight(config: Mapping[str, Any], rollout_percent: int) -> dict:
    checks = [
        {
            "name": "percentage_rollout_mode",
            "passed": config.get("retrieval_mode") == "vector",
            "actual": config.get("retrieval_mode"),
            "expected": "vector",
        },
        {
            "name": "rollout_percent",
            "passed": config.get("hybrid_percent") == rollout_percent,
            "actual": config.get("hybrid_percent"),
            "expected": rollout_percent,
        },
    ]
    for name, expected in EXPECTED_HYBRID_CONFIG.items():
        checks.append(
            {
                "name": name,
                "passed": config.get(name) == expected,
                "actual": config.get(name),
                "expected": expected,
            }
        )
    return {
        "status": "pass" if all(item["passed"] for item in checks) else "fail",
        "checks": checks,
        "config": dict(config),
    }


def _question_is_compatible(
    question: Mapping[str, Any] | None,
    row: Mapping[str, Any],
    applicable_positions: Mapping[int, set[str]],
) -> bool | None:
    if question is None:
        return None
    position_tag = row.get("position_tag")
    metadata = row.get("retrieval_metadata") or {}
    scope_mode = metadata.get("effective_scope_mode", "legacy")
    if scope_mode != "layered":
        return question.get("position_tag") == position_tag

    primary_position = question.get("primary_position_tag") or question.get("position_tag")
    if primary_position == position_tag:
        return True
    if question.get("review_status") != "approved":
        return False
    question_id = int(question["id"])
    if position_tag in applicable_positions.get(question_id, set()):
        return True
    scope = question.get("scope") or "position_specific"
    if scope == "general":
        return True
    return (
        scope == "domain_shared"
        and question.get("domain_tag") == metadata.get("position_domain")
    )


def _aggregate_cohort(
    rows: list[Mapping[str, Any]],
    question_catalog: Mapping[int, Mapping[str, Any]],
    applicable_positions: Mapping[int, set[str]],
    feedback_counts: Mapping[int, int],
) -> dict:
    durations: list[float] = []
    candidate_counts: list[float] = []
    requested_questions = 0
    bank_questions = 0
    ai_questions = 0
    selected_questions = 0
    duplicate_questions = 0
    leakage_questions = 0
    unverifiable_questions = 0
    completed = 0
    feedback_total = 0
    interviews_with_feedback = 0

    for row in rows:
        metadata = row.get("retrieval_metadata") or {}
        completed += row.get("status") == "completed"
        requested = max(0, int(row.get("total_questions") or 0))
        requested_questions += requested
        bank_questions += max(0, int(metadata.get("bank_fill_count") or 0))
        ai_questions += max(0, int(metadata.get("ai_question_count") or 0))
        candidate_counts.append(_number(metadata.get("candidate_count")))

        duration = metadata.get("retrieval_duration_ms")
        if duration is not None and _number(duration, -1) >= 0:
            durations.append(_number(duration))

        raw_ids = metadata.get("selected_bank_ids") or []
        selected_ids = [int(item) for item in raw_ids if item is not None]
        selected_questions += len(selected_ids)
        duplicate_questions += len(selected_ids) - len(set(selected_ids))
        for question_id in selected_ids:
            compatible = _question_is_compatible(
                question_catalog.get(question_id),
                row,
                applicable_positions,
            )
            if compatible is None:
                unverifiable_questions += 1
            elif not compatible:
                leakage_questions += 1

        feedback_count = int(feedback_counts.get(int(row["id"]), 0))
        feedback_total += feedback_count
        interviews_with_feedback += feedback_count > 0

    started = len(rows)
    return {
        "started_interviews": started,
        "completed_interviews": completed,
        "completion_rate": _ratio(completed, started),
        "retrieval_duration_sample_count": len(durations),
        "retrieval_p95_ms": _p95(durations),
        "average_candidate_count": (
            round(sum(candidate_counts) / len(candidate_counts), 3)
            if candidate_counts
            else None
        ),
        "requested_question_count": requested_questions,
        "bank_question_count": bank_questions,
        "bank_fill_rate": _ratio(bank_questions, requested_questions),
        "ai_question_count": ai_questions,
        "ai_question_rate": _ratio(ai_questions, requested_questions),
        "selected_bank_id_count": selected_questions,
        "duplicate_selected_id_count": duplicate_questions,
        "duplicate_selected_id_rate": _ratio(duplicate_questions, selected_questions),
        "position_leakage_count": leakage_questions,
        "position_leakage_rate": _ratio(leakage_questions, selected_questions),
        "unverifiable_selected_id_count": unverifiable_questions,
        "question_feedback_count": feedback_total,
        "interviews_with_feedback": interviews_with_feedback,
        "question_feedback_interview_rate": _ratio(interviews_with_feedback, started),
    }


def _comparison_decisions(vector: dict, hybrid: dict, gates: Mapping[str, Any]) -> list[dict]:
    decisions = []

    leakage_available = (
        hybrid["selected_bank_id_count"] > 0
        and hybrid["unverifiable_selected_id_count"] == 0
    )
    decisions.append(
        {
            "metric": "position_leakage",
            "status": (
                "pass"
                if leakage_available and hybrid["position_leakage_count"] == 0
                else "fail"
                if hybrid["position_leakage_count"] > 0
                else "unavailable"
            ),
            "actual": hybrid["position_leakage_rate"],
            "threshold": 0.0,
            "hard_rollback": hybrid["position_leakage_count"] > 0,
        }
    )

    vector_latency = vector["retrieval_p95_ms"]
    hybrid_latency = hybrid["retrieval_p95_ms"]
    latency_available = vector_latency is not None and hybrid_latency is not None and vector_latency > 0
    latency_increase = (
        round((hybrid_latency - vector_latency) / vector_latency, 6)
        if latency_available
        else None
    )
    decisions.append(
        {
            "metric": "retrieval_p95_latency_increase",
            "status": (
                "pass"
                if latency_available and latency_increase <= gates["max_latency_increase_ratio"]
                else "fail"
                if latency_available
                else "unavailable"
            ),
            "actual": latency_increase,
            "threshold": gates["max_latency_increase_ratio"],
            "hard_rollback": False,
        }
    )

    comparisons = (
        (
            "ai_question_rate_increase",
            vector["ai_question_rate"],
            hybrid["ai_question_rate"],
            gates["max_ai_rate_increase"],
            "increase",
        ),
        (
            "bank_fill_rate",
            vector["bank_fill_rate"],
            hybrid["bank_fill_rate"],
            0.0,
            "not_lower",
        ),
        (
            "duplicate_selected_id_rate",
            vector["duplicate_selected_id_rate"],
            hybrid["duplicate_selected_id_rate"],
            0.0,
            "not_higher",
        ),
    )
    for metric, baseline, candidate, tolerance, comparison in comparisons:
        available = baseline is not None and candidate is not None
        if comparison == "increase":
            actual = round(candidate - baseline, 6) if available else None
            passed = available and actual <= tolerance
        elif comparison == "not_lower":
            actual = candidate
            passed = available and candidate >= baseline
        else:
            actual = candidate
            passed = available and candidate <= baseline
        decisions.append(
            {
                "metric": metric,
                "status": "pass" if passed else "fail" if available else "unavailable",
                "actual": actual,
                "baseline": baseline,
                "threshold": tolerance,
                "hard_rollback": False,
            }
        )
    return decisions


def build_rollout_report(
    rows: list[Mapping[str, Any]],
    question_catalog: Mapping[int, Mapping[str, Any]],
    applicable_positions: Mapping[int, set[str]] | None = None,
    feedback_counts: Mapping[int, int] | None = None,
    *,
    now: datetime,
    window_start: datetime,
    rollout_percent: int,
    gates: Mapping[str, Any] | None = None,
    preflight: Mapping[str, Any] | None = None,
) -> dict:
    gates = {**DEFAULT_GATES, **(gates or {})}
    applicable_positions = applicable_positions or {}
    feedback_counts = feedback_counts or {}
    eligible = []
    for row in rows:
        metadata = row.get("retrieval_metadata") or {}
        if metadata.get("rollout_percent") == rollout_percent and metadata.get("mode") in {
            "vector",
            "hybrid",
        }:
            eligible.append(row)

    cohorts = {
        mode: _aggregate_cohort(
            [row for row in eligible if (row.get("retrieval_metadata") or {}).get("mode") == mode],
            question_catalog,
            applicable_positions,
            feedback_counts,
        )
        for mode in ("vector", "hybrid")
    }
    earliest = min((row.get("created_at") for row in eligible), default=None)
    observed_hours = (
        max(0.0, (now - earliest).total_seconds() / 3600)
        if earliest is not None
        else 0.0
    )
    observed_hours = round(observed_hours, 3)
    readiness_reasons = []
    if observed_hours < gates["min_observation_hours"]:
        readiness_reasons.append("minimum_observation_time_not_reached")
    if cohorts["hybrid"]["started_interviews"] < gates["min_hybrid_interviews"]:
        readiness_reasons.append("minimum_hybrid_sample_not_reached")
    if cohorts["vector"]["started_interviews"] == 0:
        readiness_reasons.append("vector_baseline_sample_missing")

    decisions = _comparison_decisions(cohorts["vector"], cohorts["hybrid"], gates)
    hard_rollback = any(item["hard_rollback"] for item in decisions)
    comparison_failed = any(item["status"] == "fail" for item in decisions)
    comparison_unavailable = any(item["status"] == "unavailable" for item in decisions)
    preflight_failed = preflight is not None and preflight.get("status") != "pass"
    if hard_rollback or preflight_failed:
        status = "rollback"
    elif readiness_reasons:
        status = "pending_sample"
    elif comparison_failed:
        status = "rollback"
    elif comparison_unavailable:
        status = "pending_sample"
    else:
        status = "pass"

    return {
        "generated_at": now.isoformat(),
        "status": status,
        "rollout_percent": rollout_percent,
        "window": {
            "start": window_start.isoformat(),
            "end": now.isoformat(),
            "observed_hours": observed_hours,
        },
        "sample": {
            "queried_interviews": len(rows),
            "eligible_interviews": len(eligible),
            "excluded_legacy_metadata": len(rows) - len(eligible),
        },
        "readiness": {
            "ready": not readiness_reasons,
            "reasons": readiness_reasons,
            "requirements": {
                "min_observation_hours": gates["min_observation_hours"],
                "min_hybrid_interviews": gates["min_hybrid_interviews"],
            },
        },
        "cohorts": cohorts,
        "decisions": decisions,
        "preflight": dict(preflight) if preflight is not None else None,
        "data_availability": {
            "http_error_rate": "unavailable_from_interview_database",
            "question_feedback": "available_as_explicit_issue_reports_only",
            "user_satisfaction": "unavailable_no_satisfaction_signal",
        },
    }


def _safe_runtime_config() -> dict:
    return {
        "retrieval_mode": settings.RAG_RETRIEVAL_MODE,
        "hybrid_percent": settings.RAG_HYBRID_PERCENT,
        "retrieval_version": settings.RAG_RETRIEVAL_VERSION,
        "candidate_factor": settings.RAG_CANDIDATE_FACTOR,
        "rrf_k": settings.RAG_RRF_K,
        "vector_weight": settings.RAG_VECTOR_WEIGHT,
        "lexical_weight": settings.RAG_LEXICAL_WEIGHT,
        "lexical_min_score": settings.RAG_LEXICAL_MIN_SCORE,
        "scope_mode": settings.QUESTION_SCOPE_MODE,
    }


async def load_rollout_data(window_start: datetime) -> tuple[list[dict], dict, dict, dict]:
    async with async_session() as db:
        interview_rows = (
            await db.execute(
                select(
                    Interview.id,
                    Interview.position_tag,
                    Interview.status,
                    Interview.total_questions,
                    Interview.created_at,
                    Interview.retrieval_metadata,
                )
                .where(Interview.created_at >= window_start)
                .order_by(Interview.created_at)
            )
        ).mappings().all()
        rows = [dict(row) for row in interview_rows]
        selected_ids = {
            int(question_id)
            for row in rows
            for question_id in ((row.get("retrieval_metadata") or {}).get("selected_bank_ids") or [])
            if question_id is not None
        }
        question_catalog: dict[int, dict] = {}
        applicable_positions: dict[int, set[str]] = defaultdict(set)
        if selected_ids:
            question_rows = (
                await db.execute(
                    select(
                        QuestionBank.id,
                        QuestionBank.position_tag,
                        QuestionBank.scope,
                        QuestionBank.primary_position_tag,
                        QuestionBank.domain_tag,
                        QuestionBank.review_status,
                    ).where(QuestionBank.id.in_(selected_ids))
                )
            ).mappings().all()
            question_catalog = {int(row["id"]): dict(row) for row in question_rows}
            position_rows = (
                await db.execute(
                    select(
                        QuestionApplicablePosition.question_id,
                        QuestionApplicablePosition.position_tag,
                    ).where(QuestionApplicablePosition.question_id.in_(selected_ids))
                )
            ).all()
            for question_id, position_tag in position_rows:
                applicable_positions[int(question_id)].add(position_tag)

        feedback_counts: dict[int, int] = {}
        interview_ids = [int(row["id"]) for row in rows]
        if interview_ids:
            feedback_rows = (
                await db.execute(
                    select(QuestionFeedback.interview_id, func.count())
                    .where(QuestionFeedback.interview_id.in_(interview_ids))
                    .group_by(QuestionFeedback.interview_id)
                )
            ).all()
            feedback_counts = {
                int(interview_id): int(count)
                for interview_id, count in feedback_rows
            }
        return rows, question_catalog, dict(applicable_positions), feedback_counts


def markdown_summary(report: Mapping[str, Any]) -> str:
    vector = report["cohorts"]["vector"]
    hybrid = report["cohorts"]["hybrid"]
    lines = [
        "# RAG Rollout Report",
        "",
        f"Status: **{report['status']}**",
        f"Rollout: {report['rollout_percent']}%",
        f"Observed hours: {report['window']['observed_hours']:.3f}",
        "",
        "| Metric | Vector | Hybrid |",
        "| --- | ---: | ---: |",
        f"| Started interviews | {vector['started_interviews']} | {hybrid['started_interviews']} |",
        f"| Completion rate | {vector['completion_rate']} | {hybrid['completion_rate']} |",
        f"| Retrieval P95 ms | {vector['retrieval_p95_ms']} | {hybrid['retrieval_p95_ms']} |",
        f"| Bank fill rate | {vector['bank_fill_rate']} | {hybrid['bank_fill_rate']} |",
        f"| AI question rate | {vector['ai_question_rate']} | {hybrid['ai_question_rate']} |",
        f"| Duplicate selected ID rate | {vector['duplicate_selected_id_rate']} | {hybrid['duplicate_selected_id_rate']} |",
        f"| Position leakage rate | {vector['position_leakage_rate']} | {hybrid['position_leakage_rate']} |",
        "",
        "## Gates",
        "",
        "| Gate | Status | Actual | Threshold |",
        "| --- | --- | ---: | ---: |",
    ]
    for item in report["decisions"]:
        lines.append(
            f"| {item['metric']} | {item['status']} | {item.get('actual')} | {item.get('threshold')} |"
        )
    if report["readiness"]["reasons"]:
        lines.extend(["", "Pending: " + ", ".join(report["readiness"]["reasons"])])
    return "\n".join(lines) + "\n"


def parse_args():
    parser = argparse.ArgumentParser(description="Report vector/hybrid gray-rollout safety gates")
    parser.add_argument("--window-hours", type=float, default=168.0)
    parser.add_argument("--rollout-percent", type=int, default=settings.RAG_HYBRID_PERCENT)
    parser.add_argument("--min-observation-hours", type=float, default=48.0)
    parser.add_argument("--min-hybrid-interviews", type=int, default=30)
    parser.add_argument("--max-latency-increase-ratio", type=float, default=0.20)
    parser.add_argument("--max-ai-rate-increase", type=float, default=0.05)
    parser.add_argument("--format", choices=["json", "markdown"], default="markdown")
    parser.add_argument("--output")
    return parser.parse_args()


async def run(args) -> dict:
    if not 0 <= args.rollout_percent <= 100:
        raise ValueError("rollout_percent must be between 0 and 100")
    if args.window_hours <= 0 or args.min_observation_hours < 0:
        raise ValueError("observation hours must be non-negative and window_hours must be positive")
    if args.min_hybrid_interviews < 1:
        raise ValueError("min_hybrid_interviews must be at least 1")
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(hours=args.window_hours)
    rows, catalog, positions, feedback = await load_rollout_data(window_start)
    gates = {
        "min_observation_hours": args.min_observation_hours,
        "min_hybrid_interviews": args.min_hybrid_interviews,
        "max_latency_increase_ratio": args.max_latency_increase_ratio,
        "max_ai_rate_increase": args.max_ai_rate_increase,
    }
    preflight = build_preflight(_safe_runtime_config(), args.rollout_percent)
    return build_rollout_report(
        rows,
        catalog,
        positions,
        feedback,
        now=now,
        window_start=window_start,
        rollout_percent=args.rollout_percent,
        gates=gates,
        preflight=preflight,
    )


def main():
    args = parse_args()
    report = asyncio.run(run(args))
    rendered = (
        json.dumps(report, ensure_ascii=False, indent=2)
        if args.format == "json"
        else markdown_summary(report)
    )
    print(rendered)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        output.with_suffix(".md").write_text(markdown_summary(report), encoding="utf-8")
    if report["status"] == "rollback":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
