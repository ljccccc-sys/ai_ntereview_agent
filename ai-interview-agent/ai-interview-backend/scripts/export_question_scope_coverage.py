"""Export a deterministic question-bank scope coverage snapshot."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from app.db.base import get_session_local
from app.services.backoffice.question_bank_service import QuestionBankService


async def export(output: Path) -> dict:
    async with get_session_local()() as db:
        coverage = await QuestionBankService.get_scope_coverage(db)
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "scope_mode": "legacy",
        **coverage,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("evaluations/question_scope_coverage_baseline.json"),
    )
    args = parser.parse_args()
    payload = asyncio.run(export(args.output))
    print(
        f"Exported coverage: total={payload['total']} "
        f"pending={payload['by_review_status'].get('pending', 0)} "
        f"matrix_rows={len(payload['matrix'])} output={args.output}"
    )


if __name__ == "__main__":
    main()
