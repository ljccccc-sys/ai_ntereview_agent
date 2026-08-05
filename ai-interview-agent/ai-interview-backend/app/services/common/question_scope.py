from collections.abc import Iterable, Mapping


POSITION_SPECIFIC = "position_specific"
DOMAIN_SHARED = "domain_shared"
GENERAL = "general"

PRIMARY = "primary"
COMPATIBLE = "compatible"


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
