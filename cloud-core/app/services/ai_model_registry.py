"""Global AI model registry: categories, capability filters, labels and ordering (section 14).

The registry is descriptive: it records what a provider publishes (context window,
prices, capabilities) with provenance. Nothing here invents a capability, a
benchmark score or a price -- every value is nullable and carries its source.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.models.ai_center import AIModel, AIProviderAccount

# --- model categories (section 14) -----------------------------------------------------------
MODEL_CATEGORIES = (
    "all", "chat", "research", "coding", "image", "video", "music", "audio", "presentation", "reasoning",
)

CATEGORY_LABELS: dict[str, dict[str, str]] = {
    "all": {"en": "All", "fa": "همه"},
    "chat": {"en": "Chat", "fa": "گفتگو"},
    "research": {"en": "Research", "fa": "پژوهش"},
    "coding": {"en": "Coding", "fa": "کدنویسی"},
    "image": {"en": "Image", "fa": "تصویر"},
    "video": {"en": "Video", "fa": "ویدیو"},
    "music": {"en": "Music", "fa": "موسیقی"},
    "audio": {"en": "Audio", "fa": "صدا"},
    "presentation": {"en": "Presentation", "fa": "ارائه"},
    "reasoning": {"en": "Reasoning", "fa": "استدلال"},
}

# --- capability filters (section 14) ---------------------------------------------------------
CAPABILITY_FILTERS = (
    "deep_research", "scientific_research", "knowledge_generation", "advanced_reasoning",
    "long_context", "embeddings", "multimodal_processing", "tool_calling", "structured_outputs",
)

CAPABILITY_FILTER_LABELS: dict[str, dict[str, str]] = {
    "deep_research": {"en": "Deep Research", "fa": "پژوهش عمیق"},
    "scientific_research": {"en": "Scientific Research", "fa": "پژوهش علمی"},
    "knowledge_generation": {"en": "Knowledge Generation", "fa": "تولید دانش"},
    "advanced_reasoning": {"en": "Advanced Reasoning", "fa": "استدلال پیشرفته"},
    "long_context": {"en": "Long Context", "fa": "زمینه بلند"},
    "embeddings": {"en": "Embeddings", "fa": "تعبیه‌ها"},
    "multimodal_processing": {"en": "Multimodal Processing", "fa": "پردازش چندوجهی"},
    "tool_calling": {"en": "Tool Calling", "fa": "فراخوانی ابزار"},
    "structured_outputs": {"en": "Structured Outputs", "fa": "خروجی ساخت‌یافته"},
}

# Documented threshold for the "Long Context" filter (a published context window at or above this).
LONG_CONTEXT_MIN_TOKENS = 100_000

APPROVAL_STATUSES = ("pending", "approved", "rejected")
AVAILABILITY_VALUES = ("available", "limited", "unavailable", "unknown")

# §14 sort keys. Performance and popularity are only meaningful when verified data exists;
# NULL sorts last rather than being treated as zero.
REGISTRY_SORT_KEYS = ("verified_price", "capability", "performance", "availability", "popularity")

_HEALTH_PRIORITY = (
    "healthy", "degraded", "rate_limited", "timeout", "unavailable", "quota_exhausted",
    "auth_failed", "disconnected", "unknown",
)


def labels() -> dict:
    """Persian and English labels for categories and capability filters."""
    return {
        "categories": [{"key": k, **CATEGORY_LABELS[k]} for k in MODEL_CATEGORIES],
        "capability_filters": [{"key": k, **CAPABILITY_FILTER_LABELS[k]} for k in CAPABILITY_FILTERS],
        "approval_statuses": list(APPROVAL_STATUSES),
        "availability_values": list(AVAILABILITY_VALUES),
        "long_context_min_tokens": LONG_CONTEXT_MIN_TOKENS,
        "sort_keys": list(REGISTRY_SORT_KEYS),
    }


def capability_filter_clause(key: str):
    """SQL predicate for one §14 capability filter. Unknown key -> ValueError (never a silent no-op)."""
    if key == "deep_research":
        return AIModel.capabilities.any("deep_research")
    if key == "scientific_research":
        return AIModel.capabilities.any("scientific_research")
    if key == "knowledge_generation":
        return AIModel.capabilities.any("knowledge_generation")
    if key == "advanced_reasoning":
        return or_(AIModel.supports_reasoning.is_(True),
                   AIModel.capabilities.any("reasoning"),
                   AIModel.capabilities.any("advanced_reasoning"))
    if key == "long_context":
        return AIModel.context_window >= LONG_CONTEXT_MIN_TOKENS
    if key == "embeddings":
        return AIModel.capabilities.any("embeddings")
    if key == "multimodal_processing":
        return or_(AIModel.capabilities.any("multimodal"),
                   func.cardinality(AIModel.modalities) > 1,
                   AIModel.modalities.any("image"),
                   AIModel.modalities.any("audio"),
                   AIModel.modalities.any("video"))
    if key == "tool_calling":
        return AIModel.supports_tools.is_(True)
    if key == "structured_outputs":
        return AIModel.supports_structured_output.is_(True)
    raise ValueError(f"unknown capability filter: {key}")


def category_clause(category: str):
    """SQL predicate for one §14 model category. ``all`` matches every model."""
    if category == "all":
        return None
    if category == "chat":
        return or_(AIModel.categories.any("chat"), AIModel.capabilities.any("chat"))
    if category == "research":
        return or_(AIModel.categories.any("research"), AIModel.capabilities.any("research"),
                   AIModel.capabilities.any("deep_research"), AIModel.capabilities.any("scientific_research"))
    if category == "coding":
        return or_(AIModel.categories.any("coding"), AIModel.capabilities.any("coding"))
    if category == "reasoning":
        return or_(AIModel.categories.any("reasoning"), AIModel.supports_reasoning.is_(True),
                   AIModel.capabilities.any("reasoning"), AIModel.capabilities.any("advanced_reasoning"))
    if category in ("image", "video", "music", "audio"):
        return or_(AIModel.categories.any(category), AIModel.modalities.any(category),
                   AIModel.output_modalities.any(category), AIModel.capabilities.any(category))
    if category == "presentation":
        return or_(AIModel.categories.any("presentation"), AIModel.capabilities.any("presentation"))
    raise ValueError(f"unknown model category: {category}")


def order_by_registry_sort(stmt, sort_by: str, direction: str | None):
    """Apply one of the §14 registry sort keys (with a stable id tie-breaker)."""
    from sqlalchemy import asc, desc

    descending = (direction or "desc").lower() == "desc"
    order = desc if descending else asc
    if sort_by == "verified_price":
        # Verified prices first; unverified (NULL) prices sort last, never treated as zero.
        stmt = stmt.order_by(case((AIModel.price_verified_at.isnot(None), 0), else_=1),
                             order(AIModel.input_price_per_million).nullslast())
    elif sort_by == "capability":
        stmt = stmt.order_by(order(func.cardinality(AIModel.capabilities)).nullslast())
    elif sort_by == "performance":
        stmt = stmt.order_by(order(AIModel.performance_score).nullslast())
    elif sort_by == "availability":
        stmt = stmt.order_by(order(AIModel.availability).nullslast())
    elif sort_by == "popularity":
        stmt = stmt.order_by(order(AIModel.popularity_score).nullslast())
    else:
        raise ValueError(f"unknown registry sort key: {sort_by}")
    return stmt.order_by(AIModel.id)


def provider_health_map(db: Session, *, organization_id: UUID, provider_ids) -> dict:
    """Best reported health per provider, from its provider accounts (section 14 'Health')."""
    ids = [p for p in provider_ids if p is not None]
    if not ids:
        return {}
    rows = db.execute(
        select(AIProviderAccount.provider_id, AIProviderAccount.health_status)
        .where(AIProviderAccount.organization_id == organization_id,
               AIProviderAccount.provider_id.in_(ids))
    ).all()
    states: dict = {}
    for provider_id, health in rows:
        states.setdefault(provider_id, set()).add(health or "unknown")
    out: dict = {}
    for provider_id, seen in states.items():
        for state in _HEALTH_PRIORITY:
            if state in seen:
                out[provider_id] = state
                break
        else:
            out[provider_id] = "unknown"
    return out