import json
import math
from typing import Iterable, Literal

from app.utils.text_normalizer import normalize_text


RetrievalMode = Literal["vector", "hybrid"]


def build_search_text(*parts) -> str:
    """Build a stable lexical-search document from strings and structured metadata."""
    values: list[str] = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, (list, tuple, set, dict)):
            values.append(json.dumps(part, ensure_ascii=False, sort_keys=True))
        else:
            values.append(str(part))
    return normalize_text(" ".join(values))


def normalize_hybrid_percent(hybrid_percent: int) -> int:
    """Clamp a rollout percentage to the supported stable-bucket range."""
    return max(0, min(100, int(hybrid_percent)))


def retrieval_rollout_bucket(subject_id: int | None) -> int | None:
    """Map a subject to a stable bucket without storing additional user state."""
    if subject_id is None:
        return None
    return abs(int(subject_id)) % 100


def resolve_retrieval_mode(
    configured_mode: str,
    hybrid_percent: int = 0,
    subject_id: int | None = None,
) -> RetrievalMode:
    """Return a deterministic mode so the same user stays in one rollout bucket."""
    if configured_mode == "hybrid":
        return "hybrid"
    percent = normalize_hybrid_percent(hybrid_percent)
    bucket = retrieval_rollout_bucket(subject_id)
    if bucket is not None and percent and bucket < percent:
        return "hybrid"
    return "vector"


def reciprocal_rank_fusion(
    vector_items: Iterable[dict],
    lexical_items: Iterable[dict],
    *,
    limit: int,
    rrf_k: int = 60,
    vector_weight: float = 1.0,
    lexical_weight: float = 1.0,
    recent_ids: set[int] | None = None,
    recent_penalty: float = 0.65,
    use_count_penalty: float = 0.03,
) -> list[dict]:
    """Fuse independent rankings without comparing their incompatible score scales."""
    fused: dict[int, dict] = {}
    recent_ids = recent_ids or set()

    for source, items, weight, score_key in (
        ("vector", vector_items, vector_weight, "vector_score"),
        ("lexical", lexical_items, lexical_weight, "lexical_score"),
    ):
        for rank, raw_item in enumerate(items, start=1):
            item_id = int(raw_item["id"])
            item = fused.setdefault(item_id, dict(raw_item))
            item.update({key: value for key, value in raw_item.items() if value is not None})
            item[f"{source}_rank"] = rank
            item[score_key] = raw_item.get(score_key)
            item["rrf_score"] = item.get("rrf_score", 0.0) + weight / (rrf_k + rank)

    for item in fused.values():
        reasons = []
        if item.get("vector_rank") is not None:
            reasons.append("semantic")
        if item.get("lexical_rank") is not None:
            reasons.append("keyword")

        score = float(item["rrf_score"])
        if int(item["id"]) in recent_ids:
            score *= recent_penalty
            reasons.append("recent_penalty")

        use_count = max(0, int(item.get("use_count") or 0))
        if use_count and use_count_penalty > 0:
            score /= 1.0 + math.log1p(use_count) * use_count_penalty
            reasons.append("frequency_penalty")

        vector_score = item.get("vector_score")
        lexical_score = item.get("lexical_score")
        item["similarity"] = round(
            float(vector_score if vector_score is not None else lexical_score or 0.0),
            4,
        )
        item["rrf_score"] = round(float(item["rrf_score"]), 6)
        item["final_score"] = round(score, 6)
        item["match_reasons"] = reasons
        item["retrieval_mode"] = "hybrid"

    return sorted(
        fused.values(),
        key=lambda item: (-item["final_score"], int(item["id"])),
    )[:limit]


def decorate_vector_results(
    items: Iterable[dict],
    limit: int,
    *,
    recent_ids: set[int] | None = None,
    recent_penalty: float = 0.65,
    use_count_penalty: float = 0.03,
) -> list[dict]:
    results = []
    recent_ids = recent_ids or set()
    for rank, raw_item in enumerate(items, start=1):
        item = dict(raw_item)
        score = float(item.get("vector_score") or item.get("similarity") or 0.0)
        reasons = ["semantic"]
        final_score = score
        if int(item["id"]) in recent_ids:
            final_score *= recent_penalty
            reasons.append("recent_penalty")
        use_count = max(0, int(item.get("use_count") or 0))
        if use_count and use_count_penalty > 0:
            final_score /= 1.0 + math.log1p(use_count) * use_count_penalty
            reasons.append("frequency_penalty")
        item.update(
            {
                "similarity": round(score, 4),
                "vector_score": round(score, 4),
                "vector_rank": rank,
                "lexical_score": None,
                "lexical_rank": None,
                "rrf_score": None,
                "final_score": round(final_score, 4),
                "match_reasons": reasons,
                "retrieval_mode": "vector",
            }
        )
        results.append(item)
    return sorted(results, key=lambda item: (-item["final_score"], int(item["id"])))[:limit]
