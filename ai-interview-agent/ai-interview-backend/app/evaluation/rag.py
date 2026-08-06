import json
from pathlib import Path

from app.services.common.retrieval import build_search_text


def load_and_expand_dataset(path: str | Path) -> tuple[dict, list[dict]]:
    source = json.loads(Path(path).read_text(encoding="utf-8"))
    groups = source.get("groups") or []
    cases: list[dict] = []
    seen_ids: set[str] = set()
    for group in groups:
        queries = group.get("queries") or []
        if len(queries) != 5:
            raise ValueError(f"group {group.get('id')} must contain exactly 5 queries")
        if not group.get("expected_terms"):
            raise ValueError(f"group {group.get('id')} has no expected_terms")
        for index, query in enumerate(queries, start=1):
            case_id = f"{group['id']}-{index}"
            if case_id in seen_ids:
                raise ValueError(f"duplicate case id: {case_id}")
            seen_ids.add(case_id)
            cases.append({
                "id": case_id,
                "split": group["split"],
                "position_tag": group["position_tag"],
                "position_domain": group.get("position_domain"),
                "query": query,
                "expected_terms": group["expected_terms"],
                "forbidden_position_tags": group.get("forbidden_position_tags") or [],
            })
    return source, cases


def is_relevant(case: dict, item: dict) -> bool:
    searchable = build_search_text(
        item.get("question"),
        item.get("reference_answer"),
        item.get("key_points"),
        item.get("tags"),
    )
    return any(build_search_text(term) in searchable for term in case["expected_terms"])


def evaluate_case(case: dict, items: list[dict], k: int = 10) -> dict:
    first_relevant_rank = None
    for rank, item in enumerate(items[:k], start=1):
        if is_relevant(case, item):
            first_relevant_rank = rank
            break
    forbidden_hits = [
        item["id"] for item in items[:k]
        if item.get("position_tag") in set(case["forbidden_position_tags"])
    ]
    return {
        "case_id": case["id"],
        "split": case["split"],
        "hit_at_5": bool(first_relevant_rank and first_relevant_rank <= 5),
        "hit_at_10": bool(first_relevant_rank and first_relevant_rank <= 10),
        "reciprocal_rank": 1.0 / first_relevant_rank if first_relevant_rank else 0.0,
        "first_relevant_rank": first_relevant_rank,
        "forbidden_hits": forbidden_hits,
        "result_ids": [item["id"] for item in items[:k]],
    }


def aggregate_results(results: list[dict]) -> dict:
    count = len(results)
    if not count:
        return {"cases": 0, "recall_at_5": 0.0, "recall_at_10": 0.0, "mrr": 0.0, "position_leakage_rate": 0.0}
    return {
        "cases": count,
        "recall_at_5": round(sum(item["hit_at_5"] for item in results) / count, 4),
        "recall_at_10": round(sum(item["hit_at_10"] for item in results) / count, 4),
        "mrr": round(sum(item["reciprocal_rank"] for item in results) / count, 4),
        "position_leakage_rate": round(sum(bool(item["forbidden_hits"]) for item in results) / count, 4),
    }
