import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import app.services.backoffice.question_bank_service as question_bank_module
from app.core.config import settings
from app.scripts.evaluate_rag import run


DEFAULT_DATASET = Path(__file__).resolve().parents[2] / "evaluations" / "rag_cases.json"
DEFAULT_GRID = [
    {"name": "k5_l010", "candidate_factor": 4, "rrf_k": 5, "vector_weight": 1.0, "lexical_weight": 0.10, "lexical_min_score": 0.05},
    {"name": "k10_l010", "candidate_factor": 4, "rrf_k": 10, "vector_weight": 1.0, "lexical_weight": 0.10, "lexical_min_score": 0.05},
    {"name": "k20_l010", "candidate_factor": 4, "rrf_k": 20, "vector_weight": 1.0, "lexical_weight": 0.10, "lexical_min_score": 0.05},
    {"name": "k60_l010", "candidate_factor": 4, "rrf_k": 60, "vector_weight": 1.0, "lexical_weight": 0.10, "lexical_min_score": 0.05},
    {"name": "k5_l025", "candidate_factor": 4, "rrf_k": 5, "vector_weight": 1.0, "lexical_weight": 0.25, "lexical_min_score": 0.05},
    {"name": "k10_l025", "candidate_factor": 4, "rrf_k": 10, "vector_weight": 1.0, "lexical_weight": 0.25, "lexical_min_score": 0.05},
    {"name": "k20_l025", "candidate_factor": 4, "rrf_k": 20, "vector_weight": 1.0, "lexical_weight": 0.25, "lexical_min_score": 0.05},
    {"name": "k5_l050_m010", "candidate_factor": 4, "rrf_k": 5, "vector_weight": 1.0, "lexical_weight": 0.50, "lexical_min_score": 0.10},
    {"name": "k10_l050_m010", "candidate_factor": 4, "rrf_k": 10, "vector_weight": 1.0, "lexical_weight": 0.50, "lexical_min_score": 0.10},
]


def parse_args():
    parser = argparse.ArgumentParser(description="Tune hybrid retrieval on a locked tuning split")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--split", choices=["tuning", "acceptance"], default="tuning")
    parser.add_argument("--scope-mode", choices=["legacy", "layered"], default="legacy")
    parser.add_argument("--candidate", choices=[item["name"] for item in DEFAULT_GRID])
    parser.add_argument("--output", required=True)
    return parser.parse_args()


def _evaluation_args(args, *, mode: str, config: dict | None = None):
    config = config or {}
    return SimpleNamespace(
        dataset=args.dataset,
        mode=mode,
        scope_mode=args.scope_mode,
        split=args.split,
        limit=0,
        candidate_factor=config.get("candidate_factor"),
        rrf_k=config.get("rrf_k"),
        vector_weight=config.get("vector_weight"),
        lexical_weight=config.get("lexical_weight"),
        lexical_min_score=config.get("lexical_min_score"),
    )


def _metrics(report: dict) -> dict:
    return next(iter(report["modes"].values()))["metrics"]


def _changed_case_count(baseline: dict, candidate: dict) -> int:
    baseline_cases = {
        case["case_id"]: case["result_ids"]
        for case in next(iter(baseline["modes"].values()))["cases"]
    }
    candidate_cases = next(iter(candidate["modes"].values()))["cases"]
    return sum(
        baseline_cases[case["case_id"]] != case["result_ids"]
        for case in candidate_cases
    )


def passes_quality_gate(baseline: dict, candidate: dict, changed_case_count: int) -> bool:
    return (
        candidate["position_leakage_rate"] <= baseline["position_leakage_rate"]
        and candidate["recall_at_5"] >= baseline["recall_at_5"]
        and candidate["recall_at_10"] >= baseline["recall_at_10"]
        and candidate["mrr"] >= baseline["mrr"]
        and changed_case_count > 0
    )


def _candidate_rank(item: dict) -> tuple:
    metrics = item["metrics"]
    return (
        item["passes_quality_gate"],
        metrics["mrr"],
        metrics["recall_at_5"],
        metrics["recall_at_10"],
        item["changed_case_count"],
    )


async def tune(args) -> dict:
    original_embed_text = question_bank_module.embed_text
    original_config = {
        "RAG_CANDIDATE_FACTOR": settings.RAG_CANDIDATE_FACTOR,
        "RAG_RRF_K": settings.RAG_RRF_K,
        "RAG_VECTOR_WEIGHT": settings.RAG_VECTOR_WEIGHT,
        "RAG_LEXICAL_WEIGHT": settings.RAG_LEXICAL_WEIGHT,
        "RAG_LEXICAL_MIN_SCORE": settings.RAG_LEXICAL_MIN_SCORE,
    }
    embedding_cache: dict[str, list[float]] = {}

    async def cached_embed_text(text: str) -> list[float]:
        if text not in embedding_cache:
            embedding_cache[text] = await original_embed_text(text)
        return embedding_cache[text]

    question_bank_module.embed_text = cached_embed_text
    try:
        baseline_report = await run(_evaluation_args(args, mode="vector"))
        baseline_metrics = _metrics(baseline_report)
        candidates = []
        grid = (
            [item for item in DEFAULT_GRID if item["name"] == args.candidate]
            if args.candidate
            else DEFAULT_GRID
        )
        for config in grid:
            candidate_report = await run(_evaluation_args(args, mode="hybrid", config=config))
            candidate_metrics = _metrics(candidate_report)
            changed_case_count = _changed_case_count(baseline_report, candidate_report)
            candidates.append({
                "name": config["name"],
                "config": {key: value for key, value in config.items() if key != "name"},
                "metrics": candidate_metrics,
                "changed_case_count": changed_case_count,
                "passes_quality_gate": passes_quality_gate(
                    baseline_metrics,
                    candidate_metrics,
                    changed_case_count,
                ),
                "cases": next(iter(candidate_report["modes"].values()))["cases"],
            })
    finally:
        question_bank_module.embed_text = original_embed_text
        for key, value in original_config.items():
            setattr(settings, key, value)

    ranked = sorted(candidates, key=_candidate_rank, reverse=True)
    selected = next((item["name"] for item in ranked if item["passes_quality_gate"]), None)
    return {
        "dataset_version": baseline_report["dataset_version"],
        "dataset": str(Path(args.dataset)),
        "split": args.split,
        "scope_mode": args.scope_mode,
        "requested_candidate": args.candidate,
        "case_count": baseline_report["case_count"],
        "embedding_requests": len(embedding_cache),
        "baseline": {
            "mode": "vector",
            "metrics": baseline_metrics,
            "cases": next(iter(baseline_report["modes"].values()))["cases"],
        },
        "candidates": candidates,
        "selected_candidate": selected,
    }


def markdown_summary(report: dict) -> str:
    baseline = report["baseline"]["metrics"]
    lines = [
        f"# RAG Tuning {report['dataset_version']}",
        "",
        f"Split: {report['split']} | Cases: {report['case_count']} | Scope: {report['scope_mode']}",
        f"Embedding requests: {report['embedding_requests']}",
        "",
        (
            "Vector baseline: "
            f"Recall@5={baseline['recall_at_5']:.4f}, "
            f"Recall@10={baseline['recall_at_10']:.4f}, "
            f"MRR={baseline['mrr']:.4f}, "
            f"Leakage={baseline['position_leakage_rate']:.4f}"
        ),
        "",
        "| Candidate | Factor | RRF K | Vector | Lexical | Lexical min | Recall@5 | Recall@10 | MRR | Leakage | Changed | Gate |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for item in report["candidates"]:
        config = item["config"]
        metrics = item["metrics"]
        lines.append(
            f"| {item['name']} | {config['candidate_factor']} | {config['rrf_k']} | "
            f"{config['vector_weight']:.2f} | {config['lexical_weight']:.2f} | "
            f"{config['lexical_min_score']:.2f} | {metrics['recall_at_5']:.4f} | "
            f"{metrics['recall_at_10']:.4f} | {metrics['mrr']:.4f} | "
            f"{metrics['position_leakage_rate']:.4f} | {item['changed_case_count']} | "
            f"{'PASS' if item['passes_quality_gate'] else 'FAIL'} |"
        )
    lines.extend(["", f"Selected candidate: {report['selected_candidate'] or 'none'}", ""])
    return "\n".join(lines)


def main():
    args = parse_args()
    report = asyncio.run(tune(args))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = markdown_summary(report)
    output.with_suffix(".md").write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
