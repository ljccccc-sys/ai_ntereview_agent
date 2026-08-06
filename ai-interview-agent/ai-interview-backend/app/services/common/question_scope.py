import math
from collections.abc import Iterable, Mapping


POSITION_SPECIFIC = "position_specific"
DOMAIN_SHARED = "domain_shared"
GENERAL = "general"

PRIMARY = "primary"
COMPATIBLE = "compatible"

TIER_ORDER = {
    PRIMARY: 0,
    COMPATIBLE: 1,
    DOMAIN_SHARED: 2,
    GENERAL: 3,
}


def infer_domain_tag(position_tag: str | None) -> str:
    """Infer only a broad domain; this never expands question applicability."""
    normalized = (position_tag or "").strip().lower()
    if any(token in normalized for token in ("frontend", "vue", "react")):
        return "frontend"
    if any(token in normalized for token in ("ai_", "_ai", "llm", "machine_learning", "data_science")):
        return "ai"
    if any(token in normalized for token in ("backend", "server", "java", "python", "golang")):
        return "backend"
    return "general"


def normalize_scope_fields(data: Mapping, current_position_tag: str | None = None) -> dict:
    """Fill new metadata for legacy clients that only send position_tag."""
    normalized = dict(data)
    position_tag = normalized.get("position_tag") or current_position_tag
    primary_position_tag = normalized.get("primary_position_tag") or position_tag
    normalized["primary_position_tag"] = primary_position_tag
    normalized["scope"] = normalized.get("scope") or POSITION_SPECIFIC
    normalized["domain_tag"] = normalized.get("domain_tag") or (
        GENERAL
        if normalized["scope"] == GENERAL
        else infer_domain_tag(primary_position_tag)
    )
    normalized["review_status"] = normalized.get("review_status") or "pending"
    return normalized


def normalize_applicable_positions(
    positions: Iterable[Mapping] | None,
    primary_position_tag: str,
) -> list[dict]:
    """Return one canonical row per position and guarantee exactly one primary row."""
    by_position: dict[str, str] = {}
    for item in positions or []:
        tag = str(item.get("position_tag") or "").strip()
        if not tag:
            continue
        applicability = item.get("applicability") or COMPATIBLE
        by_position[tag] = applicability

    by_position[primary_position_tag] = PRIMARY
    for tag, applicability in list(by_position.items()):
        if tag != primary_position_tag and applicability == PRIMARY:
            by_position[tag] = COMPATIBLE

    return [
        {"position_tag": tag, "applicability": applicability}
        for tag, applicability in sorted(by_position.items())
    ]


def max_ai_questions(total_questions: int, ratio: float, enabled: bool = True) -> int:
    """Allow at most one AI question for the supported 1-10 question interviews."""
    if not enabled or total_questions <= 0 or ratio <= 0:
        return 0
    return min(1, total_questions, math.ceil(total_questions * min(1.0, ratio)))


def resolve_selection_tier(
    item: Mapping,
    *,
    position_tag: str,
    position_domain: str,
    compatible_ids: set[int] | None = None,
) -> str:
    """Return the highest-priority approved applicability tier for a candidate."""
    primary_tag = item.get("primary_position_tag") or item.get("position_tag")
    if primary_tag == position_tag:
        return PRIMARY
    if int(item["id"]) in (compatible_ids or set()):
        return COMPATIBLE
    if item.get("scope") == DOMAIN_SHARED and item.get("domain_tag") == position_domain:
        return DOMAIN_SHARED
    return GENERAL
