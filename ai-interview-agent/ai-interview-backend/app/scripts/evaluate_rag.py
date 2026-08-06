import argparse
import asyncio
import json
from pathlib import Path

from app.db.session import async_session
from app.evaluation.rag import aggregate_results, evaluate_case, load_and_expand_dataset
from app.core.config import settings
from app.services.backoffice.question_bank_service import QuestionBankService


DEFAULT_DATASET = Path(__file__).resolve().parents[2] / "evaluations" / "rag_cases.json"


def parse_args():
    parser = argparse.ArgumentParser(description="Evaluate vector and hybrid question retrieval")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--mode", choices=["vector", "hybrid", "both"], default="both")
    parser.add_argument(
        "--scope-mode",
        choices=["legacy", "layered", "both"],
        default="legacy",
    )
    parser.add_argument("--split", choices=["tuning", "acceptance", "all"], default="all")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output")
    parser.add_argument("--validate-dataset", action="store_true")
    parser.add_argument("--candidate-factor", type=int)
    parser.add_argument("--rrf-k", type=int)
    parser.add_argument("--vector-weight", type=float)
    parser.add_argument("--lexical-weight", type=float)
    parser.add_argument("--lexical-min-score", type=float)
    return parser.parse_args()


def resolve_retrieval_config(args) -> dict:
    config = {
        "candidate_factor": getattr(args, "candidate_factor", None),
        "rrf_k": getattr(args, "rrf_k", None),
        "vector_weight": getattr(args, "vector_weight", None),
        "lexical_weight": getattr(args, "lexical_weight", None),
        "lexical_min_score": getattr(args, "lexical_min_score", None),
    }
    defaults = {
        "candidate_factor": settings.RAG_CANDIDATE_FACTOR,
        "rrf_k": settings.RAG_RRF_K,
        "vector_weight": settings.RAG_VECTOR_WEIGHT,
        "lexical_weight": settings.RAG_LEXICAL_WEIGHT,
        "lexical_min_score": settings.RAG_LEXICAL_MIN_SCORE,
    }
    config = {
        key: defaults[key] if value is None else value
        for key, value in config.items()
    }
    if not 1 <= config["candidate_factor"] <= 20:
        raise ValueError("candidate_factor must be between 1 and 20")
    if config["rrf_k"] < 1:
        raise ValueError("rrf_k must be at least 1")
    if config["vector_weight"] < 0 or config["lexical_weight"] < 0:
        raise ValueError("retrieval weights cannot be negative")
    if config["vector_weight"] == 0 and config["lexical_weight"] == 0:
        raise ValueError("at least one retrieval weight must be positive")
    if not 0 <= config["lexical_min_score"] <= 1:
        raise ValueError("lexical_min_score must be between 0 and 1")
    return config


def apply_retrieval_config(config: dict) -> None:
    settings.RAG_CANDIDATE_FACTOR = config["candidate_factor"]
    settings.RAG_RRF_K = config["rrf_k"]
    settings.RAG_VECTOR_WEIGHT = config["vector_weight"]
    settings.RAG_LEXICAL_WEIGHT = config["lexical_weight"]
    settings.RAG_LEXICAL_MIN_SCORE = config["lexical_min_score"]


async def run(args) -> dict:
    retrieval_config = resolve_retrieval_config(args)
    apply_retrieval_config(retrieval_config)
    source, cases = load_and_expand_dataset(args.dataset)
    if args.split != "all":
        cases = [case for case in cases if case["split"] == args.split]
    if args.limit > 0:
        cases = cases[:args.limit]
    modes = ["vector", "hybrid"] if args.mode == "both" else [args.mode]
    scope_modes = ["legacy", "layered"] if args.scope_mode == "both" else [args.scope_mode]
    report = {
        "dataset_version": source["version"],
        "case_count": len(cases),
        "retrieval_modes": modes,
        "scope_modes": scope_modes,
        "retrieval_config": retrieval_config,
        "modes": {},
    }

    async with async_session() as db:
        for scope_mode in scope_modes:
            for mode in modes:
                case_results = []
                for case in cases:
                    items = await QuestionBankService.retrieve_questions(
                        query=case["query"],
                        db=db,
                        k=10,
                        position_tag=case["position_tag"],
                        position_domain=case.get("position_domain"),
                        min_score=0.0,
                        mode=mode,
                        scope_mode=scope_mode,
                    )
                    case_results.append(evaluate_case(case, items))
                key = mode if len(scope_modes) == 1 and scope_mode == "legacy" else f"{mode}:{scope_mode}"
                report["modes"][key] = {
                    "retrieval_mode": mode,
                    "scope_mode": scope_mode,
                    "metrics": aggregate_results(case_results),
                    "cases": case_results,
                }
    return report


def markdown_summary(report: dict) -> str:
    lines = [
        f"# RAG Evaluation {report['dataset_version']}",
        "",
        f"Cases: {report['case_count']}",
        "",
        (
            "Config: "
            f"candidate_factor={report['retrieval_config']['candidate_factor']}, "
            f"rrf_k={report['retrieval_config']['rrf_k']}, "
            f"vector_weight={report['retrieval_config']['vector_weight']}, "
            f"lexical_weight={report['retrieval_config']['lexical_weight']}, "
            f"lexical_min_score={report['retrieval_config']['lexical_min_score']}"
        ),
        "",
        "| Mode | Scope | Recall@5 | Recall@10 | MRR | Position leakage |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for mode, result in report["modes"].items():
        metrics = result["metrics"]
        lines.append(
            f"| {result.get('retrieval_mode', mode)} | {result.get('scope_mode', 'legacy')} | "
            f"{metrics['recall_at_5']:.4f} | {metrics['recall_at_10']:.4f} | "
            f"{metrics['mrr']:.4f} | {metrics['position_leakage_rate']:.4f} |"
        )
    return "\n".join(lines) + "\n"


def main():
    args = parse_args()
    source, cases = load_and_expand_dataset(args.dataset)
    if args.validate_dataset:
        split_counts = {
            "tuning": sum(case["split"] == "tuning" for case in cases),
            "acceptance": sum(case["split"] == "acceptance" for case in cases),
        }
        expected_total = int(source.get("expected_case_count", 100))
        expected_splits = source.get(
            "expected_split_counts",
            {"tuning": 60, "acceptance": 40},
        )
        if len(cases) != expected_total or split_counts != expected_splits:
            raise SystemExit(
                f"invalid dataset distribution: total={len(cases)} splits={split_counts} "
                f"expected_total={expected_total} expected_splits={expected_splits}"
            )
        print(
            f"dataset={source['version']} total={expected_total} "
            f"tuning={split_counts['tuning']} acceptance={split_counts['acceptance']}"
        )
        return

    report = asyncio.run(run(args))
    print(markdown_summary(report))
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        output.with_suffix(".md").write_text(markdown_summary(report), encoding="utf-8")


if __name__ == "__main__":
    main()
