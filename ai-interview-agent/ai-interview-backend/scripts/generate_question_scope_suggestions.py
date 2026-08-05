"""Generate review-only scope suggestions without changing question-bank data."""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.db.base import get_session_local
from app.models.question_bank import QuestionBank


BACKEND_SHARED_POSITIONS = [
    "python_backend",
    "java_backend",
    "fullstack",
    "ai_application",
]
BACKEND_SHARED_TERMS = {
    "database",
    "mysql",
    "postgresql",
    "redis",
    "api",
    "restful",
    "消息队列",
    "message queue",
    "mq",
    "事务",
}
KEEP_SPECIFIC_TERMS = {"asyncio", "jvm", "vue", "prompt"}


def suggest_scope(question: QuestionBank) -> dict | None:
    searchable = " ".join([
        question.question or "",
        " ".join(question.tags or []),
        question.position_tag or "",
    ]).lower()

    if any(term in searchable for term in KEEP_SPECIFIC_TERMS):
        return None
    if question.category == "behavioral":
        return {
            "suggested_scope": "general",
            "suggested_domain_tag": "general",
            "suggested_applicable_positions": [],
            "reason": "behavioral question candidate for general scope",
        }
    matched = sorted(term for term in BACKEND_SHARED_TERMS if term in searchable)
    if matched:
        return {
            "suggested_scope": "domain_shared",
            "suggested_domain_tag": "backend",
            "suggested_applicable_positions": BACKEND_SHARED_POSITIONS,
            "reason": f"backend shared terms: {', '.join(matched)}",
        }
    return None


async def generate(output: Path) -> int:
    async with get_session_local()() as db:
        questions = (await db.execute(select(QuestionBank).order_by(QuestionBank.id))).scalars().all()

    suggestions = []
    for question in questions:
        suggestion = suggest_scope(question)
        if suggestion:
            suggestions.append({
                "question_id": question.id,
                "question": question.question,
                "current_position_tag": question.position_tag,
                "approved": False,
                **suggestion,
            })

    output.write_text(json.dumps(suggestions, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(suggestions)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("question_scope_suggestions.json"),
    )
    args = parser.parse_args()
    count = asyncio.run(generate(args.output))
    print(f"Generated {count} unapproved suggestions: {args.output}")


if __name__ == "__main__":
    main()
