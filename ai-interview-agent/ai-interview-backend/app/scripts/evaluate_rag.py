import argparse
import asyncio
import json
from pathlib import Path

from app.db.session import async_session
from app.evaluation.rag import aggregate_results, evaluate_case, load_and_expand_dataset
from app.services.backoffice.question_bank_service import QuestionBankService


DEFAULT_DATASET = Path(__file__).resolve().parents[2] / "evaluations" / "rag_cases.json"


def parse_args():
    parser = argparse.ArgumentParser(description="Evaluate vector and hybrid question retrieval")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--mode", choices=["vector", "hybrid", "both"], default="both")
    parser.add_argument("--split", choices=["tuning", "acceptance", "all"], default="all")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output")
    parser.add_argument("--validate-dataset", action="store_true")
    return parser.parse_args()


async def run(args) -> dict:
    source, cases = load_and_expand_dataset(args.dataset)
    if args.split != "all":
        cases = [case for case in cases if case["split"] == args.split]
    if args.limit > 0:
        cases = cases[:args.limit]
    modes = ["vector", "hybrid"] if args.mode == "both" else [args.mode]
    report = {"dataset_version": source["version"], "case_count": len(cases), "modes": {}}

    async with async_session() as db:
        for mode in modes:
            case_results = []
            for case in cases:
                items = await QuestionBankService.retrieve_questions(
                    query=case["query"],
                    db=db,
                    k=10,
                    position_tag=case["position_tag"],
                    min_score=0.0,
                    mode=mode,
                )
                case_results.append(evaluate_case(case, items))
            report["modes"][mode] = {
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
        "| Mode | Recall@5 | Recall@10 | MRR | Position leakage |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for mode, result in report["modes"].items():
        metrics = result["metrics"]
        lines.append(
            f"| {mode} | {metrics['recall_at_5']:.4f} | {metrics['recall_at_10']:.4f} | "
            f"{metrics['mrr']:.4f} | {metrics['position_leakage_rate']:.4f} |"
        )
    return "\n".join(lines) + "\n"


def main():
    args = parse_args()
    source, cases = load_and_expand_dataset(args.dataset)
    if args.validate_dataset:
        tuning = sum(case["split"] == "tuning" for case in cases)
        acceptance = sum(case["split"] == "acceptance" for case in cases)
        if len(cases) != 100 or tuning != 60 or acceptance != 40:
            raise SystemExit(f"invalid dataset distribution: total={len(cases)} tuning={tuning} acceptance={acceptance}")
        print(f"dataset={source['version']} total=100 tuning=60 acceptance=40")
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
