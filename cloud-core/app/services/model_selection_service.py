"""Section 15: AIOL Intelligent Task-Based Model Discovery, Comparison and Selection.

Deterministic, explainable and evidence-based:

* A natural-language task description (Persian or English) is analysed into explicit requirements:
  task type, complexity, required reasoning, required scientific accuracy, input modalities,
  output requirements, tool requirements, latency sensitivity and privacy requirement.
* Candidates are the tenant's registered models (section 14 global model registry) joined with
  provider health. Nothing is invented: a dimension without registered data is reported as
  ``unknown`` and excluded from the weighted score rather than guessed.
* Every score carries its evidence class: ``official_benchmark``, ``independent_evaluation``,
  ``aiol_measured`` or ``estimated_suitability``. Estimated suitability is never presented as a
  verified benchmark result.
* Both manual selection (operator names the model) and automatic selection (highest estimated
  task suitability among eligible models) are supported.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ai_center import AIModel, AIProvider
from app.services import ai_model_registry as registry

TASK_TYPES = ("scientific_research", "deep_research", "knowledge_generation", "coding", "data_analysis",
              "summarization", "translation", "media_generation", "general_chat", "unknown")

EVIDENCE_CLASSES = ("official_benchmark", "independent_evaluation", "aiol_measured", "estimated_suitability")

# Task type -> capability tokens that make a model a direct match for that task.
TASK_CAPABILITY_TOKENS: dict[str, tuple[str, ...]] = {
    "scientific_research": ("scientific_research", "research"),
    "deep_research": ("deep_research", "research"),
    "knowledge_generation": ("knowledge_generation",),
    "coding": ("coding",),
    "data_analysis": ("data_analysis", "analysis"),
    "summarization": ("summarization",),
    "translation": ("translation",),
    "media_generation": ("image", "video", "audio", "music"),
    "general_chat": ("chat",),
    "unknown": (),
}

# Documented weights per task type (each dimension weight is relative; applicable weights are renormalised).
_DEFAULT_WEIGHTS = {"capability": 25, "reasoning": 20, "scientific": 15, "context": 10, "tools": 10,
                    "structured_output": 5, "modality": 10, "availability": 10, "price": 5, "performance": 5}
TASK_WEIGHTS: dict[str, dict[str, int]] = {
    "scientific_research": {"capability": 25, "reasoning": 20, "scientific": 20, "context": 10, "tools": 5,
                            "structured_output": 5, "modality": 5, "availability": 5, "price": 5, "performance": 5},
    "deep_research": {"capability": 25, "reasoning": 20, "scientific": 15, "context": 15, "tools": 10,
                      "structured_output": 5, "modality": 5, "availability": 5, "price": 5, "performance": 5},
    "knowledge_generation": {"capability": 25, "reasoning": 15, "scientific": 20, "context": 15, "tools": 5,
                             "structured_output": 10, "modality": 5, "availability": 5, "price": 5, "performance": 5},
    "coding": {"capability": 25, "reasoning": 20, "scientific": 5, "context": 10, "tools": 15,
               "structured_output": 10, "modality": 5, "availability": 5, "price": 5, "performance": 5},
    "data_analysis": {"capability": 25, "reasoning": 15, "scientific": 10, "context": 10, "tools": 15,
                      "structured_output": 10, "modality": 5, "availability": 5, "price": 5, "performance": 5},
    "summarization": {"capability": 25, "reasoning": 10, "scientific": 10, "context": 20, "tools": 5,
                      "structured_output": 5, "modality": 10, "availability": 10, "price": 5, "performance": 5},
    "translation": {"capability": 25, "reasoning": 10, "scientific": 10, "context": 15, "tools": 5,
                    "structured_output": 5, "modality": 10, "availability": 10, "price": 5, "performance": 5},
    "media_generation": {"capability": 25, "reasoning": 5, "scientific": 5, "context": 5, "tools": 5,
                         "structured_output": 5, "modality": 25, "availability": 15, "price": 10, "performance": 10},
    "general_chat": {"capability": 20, "reasoning": 15, "scientific": 5, "context": 10, "tools": 10,
                     "structured_output": 10, "modality": 10, "availability": 15, "price": 5, "performance": 5},
    "unknown": dict(_DEFAULT_WEIGHTS),
}

SCORING_METHOD = {
    "name": "aiol_estimated_task_suitability_v1",
    "description": ("Weighted average of per-dimension suitability scores derived from the tenant's registered "
                    "model registry (section 14) and provider health. Dimensions without registered data are "
                    "reported as unknown and excluded from the weighted average; nothing is guessed."),
    "dimensions": ["capability", "reasoning", "scientific", "context", "tools", "structured_output",
                   "modality", "availability", "price", "performance"],
    "weights_by_task_type": TASK_WEIGHTS,
    "evidence_classes": list(EVIDENCE_CLASSES),
    "notes": [
        "estimated_task_suitability is a suitability estimate, not a benchmark result.",
        "price is scored only from verified published prices (price_verified_at + input_price_per_million).",
        "performance is scored only from a registered performance_score with a stated performance_source.",
        "latency is not scored: no measured latency data is registered.",
        "privacy is a hard preference: local endpoints are preferred when the task requires privacy.",
    ],
}


# --------------------------------------------------------------------------- analysis
def _norm(text: str) -> str:
    return (text or "").lower().replace("\u064a", "\u06cc").replace("\u0643", "\u06a9").replace("\u200c", " ")


_TERMS: dict[str, tuple[str, ...]] = {
    "scientific": ("scientific", "science", "research paper", "citation", "evidence", "peer review", "systematic review",
                   "meta-analysis", "scholarly", "journal", "doi", "علمی", "پژوهش", "تحقیق", "مقاله", "منبع", "استناد",
                   "شواهد", "مرور نظام", "فراتحلیل", "دانشگاهی", "ژورنال"),
    "deep_research": ("deep research", "comprehensive review", "literature review", "in-depth", "investigate",
                      "تحقیق عمیق", "پژوهش عمیق", "بررسی جامع", "گزارش جامع", "مرور جامع", "بررسی عمیق"),
    "knowledge_generation": ("knowledge base", "knowledge generation", "encyclopedia", "wiki", "document knowledge",
                             "knowledge article", "تولید دانش", "دانشنامه", "پایگاه دانش", "مقاله دانش", "مستندسازی دانش"),
    "coding": ("code", "coding", "programming", "script", "debug", "bug", "function", "class", "repository", "python",
               "javascript", "typescript", "sql", "api endpoint", "refactor", "کد", "برنامه نویسی", "اسکریپت",
               "دیباگ", "باگ", "تابع", "ریپازیتوری", "پایتون", "جاوااسکریپت", "برنامه‌نویسی"),
    "reasoning": ("reason", "reasoning", "logic", "analyze", "analysis", "complex", "step by step", "math", "proof",
                  "derive", "inference", "استدلال", "منطق", "تحلیل", "پیچیده", "چند مرحله", "گام به گام", "ریاضی", "اثبات"),
    "complexity": ("complex", "comprehensive", "in-depth", "multi-step", "detailed", "extensive", "large", "پیچیده",
                   "جامع", "عمیق", "چند مرحله", "مفصل", "حجیم", "گسترده"),
    "long_context": ("long document", "long text", "whole book", "multiple documents", "large document", "many pages",
                     "متن بلند", "سند بلند", "چند سند", "کل کتاب", "کل مقاله", "حجم زیاد", "طولانی", "چند مقاله"),
    "tools": ("tool", "tools", "web search", "browse", "function calling", "api call", "database", "file access",
              "ابزار", "جستجوی وب", "جستجو", "فراخوانی", "پایگاه داده", "دسترسی به فایل"),
    "structured_output": ("json", "structured", "schema", "csv", "table", "tabular", "جدول", "ساختارمند", "قالب",
                          "اسکیما", "اسکیمای"),
    "latency": ("fast", "quick", "real-time", "realtime", "low latency", "asap", "urgent", "سریع", "فوری",
                "بلادرنگ", "کمترین زمان", "تاخیر", "تأخیر"),
    "privacy": ("confidential", "private", "privacy", "sensitive", "internal only", "offline", "local only", "on-premise",
                "محرمانه", "خصوصی", "محرمانگی", "داخلی", "آفلاین", "محلی", "اطلاعات حساس", "بدون ارسال"),
    "image_input": ("image", "picture", "photo", "diagram", "scan", "screenshot", "تصویر", "عکس", "نمودار", "اسکن"),
    "audio_input": ("audio", "voice", "speech", "transcribe", "transcription", "صدا", "صوتی", "ویس", "گفتار", "مصاحبه"),
    "video_input": ("video", "ویدیو", "فیلم"),
    "image_output": ("generate image", "create image", "draw", "illustration", "تولید تصویر", "ایجاد تصویر", "طراحی تصویر"),
    "audio_output": ("text to speech", "tts", "generate audio", "generate voice", "تولید صدا", "تبدیل متن به گفتار"),
    "video_output": ("generate video", "create video", "تولید ویدیو", "ساخت ویدیو"),
    "translation": ("translate", "translation", "ترجمه"),
    "summarization": ("summarize", "summary", "abstract", "خلاصه", "چکیده"),
    "data_analysis": ("data analysis", "statistics", "statistical", "dataset", "analytics", "dashboard", "تحلیل داده",
                      "آمار", "داده", "داشبورد", "گزارش عددی"),
    "citations": ("citation", "citations", "references", "cite", "منبع", "منابع", "استناد", "ارجاع"),
    "long_form": ("long-form", "long form", "report", "article", "chapter", "گزارش", "مقاله", "فصل", "مفصل"),
}


def _matches(text: str, key: str) -> list[str]:
    return [t for t in _TERMS[key] if t in text]


def _detect_language(text: str) -> str:
    has_fa = any("\u0600" <= ch <= "\u06ff" for ch in text)
    has_en = any("a" <= ch <= "z" for ch in text.lower())
    if has_fa and has_en:
        return "mixed"
    if has_fa:
        return "fa"
    return "en"


@dataclass
class TaskRequirements:
    description: str
    language: str
    task_type: str
    complexity: str
    reasoning: str
    scientific_accuracy: str
    input_modalities: list[str] = field(default_factory=list)
    output_modalities: list[str] = field(default_factory=list)
    output_requirements: list[str] = field(default_factory=list)
    tool_requirements: list[str] = field(default_factory=list)
    latency_sensitivity: str = "low"
    privacy_requirement: str = "standard"
    evidence: dict[str, list[str]] = field(default_factory=dict)


def analyze_task(description: str) -> TaskRequirements:
    """Analyse a Persian or English natural-language task description into explicit requirements."""
    text = _norm(description)
    ev = {k: _matches(text, k) for k in _TERMS}
    lang = _detect_language(description or "")

    if ev["scientific"] and (ev["deep_research"] or "research" in text or "پژوهش" in text or "تحقیق" in text):
        task_type = "scientific_research"
    elif ev["deep_research"]:
        task_type = "deep_research"
    elif ev["knowledge_generation"]:
        task_type = "knowledge_generation"
    elif ev["coding"]:
        task_type = "coding"
    elif ev["data_analysis"]:
        task_type = "data_analysis"
    elif ev["translation"]:
        task_type = "translation"
    elif ev["summarization"]:
        task_type = "summarization"
    elif ev["image_output"] or ev["audio_output"] or ev["video_output"]:
        task_type = "media_generation"
    elif ev["scientific"]:
        task_type = "scientific_research"
    elif text.strip():
        task_type = "general_chat"
    else:
        task_type = "unknown"

    core_knowledge = task_type in ("scientific_research", "deep_research", "knowledge_generation")

    if ev["complexity"] or len(text) > 400 or task_type == "deep_research":
        complexity = "high"
    elif core_knowledge or task_type in ("coding", "data_analysis") or len(text) > 120:
        complexity = "medium"
    else:
        complexity = "low"

    if ev["reasoning"] or core_knowledge or (task_type == "coding" and complexity != "low"):
        reasoning = "high" if (ev["reasoning"] or complexity == "high") else "medium"
    elif task_type in ("data_analysis", "summarization", "translation"):
        reasoning = "medium"
    else:
        reasoning = "low"

    if core_knowledge:
        scientific = "high"
    elif task_type in ("summarization", "translation", "data_analysis"):
        scientific = "medium"
    else:
        scientific = "low"

    input_modalities = ["text"]
    if ev["image_input"]:
        input_modalities.append("image")
    if ev["audio_input"]:
        input_modalities.append("audio")
    if ev["video_input"]:
        input_modalities.append("video")

    output_modalities = ["text"]
    if ev["image_output"]:
        output_modalities.append("image")
    if ev["audio_output"]:
        output_modalities.append("audio")
    if ev["video_output"]:
        output_modalities.append("video")

    output_requirements: list[str] = []
    if ev["structured_output"]:
        output_requirements.append("structured_output")
    if ev["long_form"] or complexity == "high":
        output_requirements.append("long_form")
    if ev["citations"] or core_knowledge:
        output_requirements.append("citations")
    if "table" in ev["structured_output"] or "جدول" in ev["structured_output"]:
        output_requirements.append("table")
    if task_type == "coding":
        output_requirements.append("code")

    tool_requirements: list[str] = []
    if ev["tools"]:
        tool_requirements.append("tools")
    if "structured_output" in output_requirements:
        tool_requirements.append("structured_output")

    latency = "high" if ev["latency"] else ("medium" if complexity == "low" else "low")
    privacy = "high" if ev["privacy"] else "standard"

    return TaskRequirements(
        description=description, language=lang, task_type=task_type, complexity=complexity,
        reasoning=reasoning, scientific_accuracy=scientific, input_modalities=input_modalities,
        output_modalities=output_modalities, output_requirements=output_requirements,
        tool_requirements=tool_requirements, latency_sensitivity=latency, privacy_requirement=privacy,
        evidence={k: v for k, v in ev.items() if v},
    )


# --------------------------------------------------------------------------- evidence classification
def classify_evidence(source: str | None) -> str:
    """Map a free-text ``performance_source`` to one of the four section-15 evidence classes."""
    s = (source or "").strip().lower()
    if s.startswith("official") or "official benchmark" in s or "official_benchmark" in s:
        return "official_benchmark"
    if s.startswith("independent") or "independent evaluation" in s or "independent_evaluation" in s:
        return "independent_evaluation"
    if s.startswith("aiol") or "aiol measured" in s or "aiol_measured" in s:
        return "aiol_measured"
    return "estimated_suitability"


# --------------------------------------------------------------------------- scoring
def _is_local_provider(provider: AIProvider | None) -> bool:
    base = (provider.api_base_url or "") if provider else ""
    try:
        endpoint = urlsplit(base)
    except ValueError:
        return False
    return endpoint.scheme in {"http", "https"} and endpoint.hostname in {
        "localhost", "127.0.0.1", "0.0.0.0", "::1",
    }


def _score_dimension(key: str, model: AIModel, req: TaskRequirements, *, health: str | None,
                     max_price: Decimal | None, max_perf: Decimal | None, local: bool) -> dict:
    """Return {key, score (0..1 or None), basis, note} for one requirement dimension."""
    caps = list(model.capabilities or [])

    if key == "capability":
        tokens = TASK_CAPABILITY_TOKENS.get(req.task_type, ())
        if not tokens:
            return {"key": key, "score": None, "basis": "unknown", "note": "task type has no capability token"}
        if not caps and not (model.categories or []):
            return {"key": key, "score": None, "basis": "unknown", "note": "model capabilities are not registered"}
        hit = any(t in caps for t in tokens) or any(t in (model.categories or []) for t in tokens)
        return {"key": key, "score": 1.0 if hit else 0.3, "basis": "verified_model_data",
                "note": f"task '{req.task_type}' capability match: {hit}"}

    if key == "reasoning":
        if req.reasoning == "low":
            return {"key": key, "score": None, "basis": "unknown", "note": "reasoning not required"}
        if model.supports_reasoning is True:
            return {"key": key, "score": 1.0, "basis": "verified_model_data", "note": "reasoning support registered"}
        if model.supports_reasoning is False:
            return {"key": key, "score": 0.2, "basis": "verified_model_data", "note": "reasoning support registered false"}
        if any(c in caps for c in ("reasoning", "advanced_reasoning")):
            return {"key": key, "score": 0.8, "basis": "verified_model_data", "note": "reasoning capability token"}
        return {"key": key, "score": None, "basis": "unknown", "note": "reasoning support not registered"}

    if key == "scientific":
        if req.scientific_accuracy != "high":
            return {"key": key, "score": None, "basis": "unknown", "note": "high scientific accuracy not required"}
        if any(c in caps for c in ("scientific_research", "research", "knowledge_generation")):
            return {"key": key, "score": 1.0, "basis": "estimated_suitability", "note": "scientific capability token"}
        if model.supports_reasoning is True:
            return {"key": key, "score": 0.5, "basis": "estimated_suitability", "note": "reasoning model, no scientific token"}
        return {"key": key, "score": 0.2, "basis": "estimated_suitability", "note": "no scientific capability registered"}

    if key == "context":
        long_required = "long_context" in req.evidence or req.complexity == "high"
        if not long_required and req.complexity != "medium":
            return {"key": key, "score": None, "basis": "unknown", "note": "context size not relevant for this task"}
        if model.context_window is None:
            return {"key": key, "score": None, "basis": "unknown", "note": "context window not registered"}
        if long_required:
            if model.context_window >= registry.LONG_CONTEXT_MIN_TOKENS:
                score = 1.0
            elif model.context_window >= 32_000:
                score = 0.6
            else:
                score = 0.2
        else:
            score = 1.0 if model.context_window >= 32_000 else (0.6 if model.context_window >= 8_000 else 0.2)
        return {"key": key, "score": score, "basis": "verified_model_data",
                "note": f"context_window={model.context_window} (complexity={req.complexity})"}

    if key == "tools":
        if "tools" not in req.tool_requirements:
            return {"key": key, "score": None, "basis": "unknown", "note": "tools not required"}
        if model.supports_tools is None:
            return {"key": key, "score": None, "basis": "unknown", "note": "tool support not registered"}
        return {"key": key, "score": 1.0 if model.supports_tools else 0.0, "basis": "verified_model_data",
                "note": f"supports_tools={model.supports_tools}"}

    if key == "structured_output":
        if "structured_output" not in req.output_requirements:
            return {"key": key, "score": None, "basis": "unknown", "note": "structured output not required"}
        if model.supports_structured_output is None:
            return {"key": key, "score": None, "basis": "unknown", "note": "structured output support not registered"}
        return {"key": key, "score": 1.0 if model.supports_structured_output else 0.0, "basis": "verified_model_data",
                "note": f"supports_structured_output={model.supports_structured_output}"}

    if key == "modality":
        needed_in = [m for m in req.input_modalities if m != "text"]
        needed_out = [m for m in req.output_modalities if m != "text"]
        if not needed_in and not needed_out:
            return {"key": key, "score": None, "basis": "unknown", "note": "text-only task"}
        mods = list(model.modalities or [])
        out_mods = list(model.output_modalities or [])
        if (needed_in and not mods) or (needed_out and not out_mods):
            return {"key": key, "score": None, "basis": "unknown", "note": "modalities not registered"}
        hits = sum(1 for m in needed_in if m in mods) + sum(1 for m in needed_out if m in out_mods)
        total = len(needed_in) + len(needed_out)
        return {"key": key, "score": hits / total if total else None, "basis": "verified_model_data",
                "note": f"{hits}/{total} required modalities registered"}

    if key == "availability":
        parts = []
        if model.availability == "available":
            parts.append(1.0)
        elif model.availability == "limited":
            parts.append(0.5)
        elif model.availability == "unavailable":
            parts.append(0.0)
        if health in ("healthy",):
            parts.append(1.0)
        elif health == "unknown":
            parts.append(0.6)
        elif health == "degraded":
            parts.append(0.4)
        elif health:
            parts.append(0.1)
        if not parts:
            return {"key": key, "score": None, "basis": "unknown", "note": "availability and health not registered"}
        return {"key": key, "score": min(parts), "basis": "verified_model_data",
                "note": f"availability={model.availability} health={health}"}

    if key == "price":
        if model.price_verified_at is None or model.input_price_per_million is None or max_price is None:
            return {"key": key, "score": None, "basis": "unknown", "note": "verified published price not registered"}
        if max_price <= 0:
            return {"key": key, "score": 1.0, "basis": "verified_published_price", "note": "zero verified price"}
        score = float(1 - (Decimal(model.input_price_per_million) / max_price))
        return {"key": key, "score": max(0.0, min(1.0, score)), "basis": "verified_published_price",
                "note": f"input price {model.input_price_per_million} {model.price_currency or ''} /M (verified)"}

    if key == "performance":
        if model.performance_score is None or not model.performance_source or max_perf is None:
            return {"key": key, "score": None, "basis": "unknown", "note": "performance data not registered"}
        score = float(Decimal(model.performance_score) / max_perf) if max_perf > 0 else 0.0
        return {"key": key, "score": max(0.0, min(1.0, score)), "basis": classify_evidence(model.performance_source),
                "note": f"performance_score={model.performance_score} source={model.performance_source}"}

    return {"key": key, "score": None, "basis": "unknown", "note": "unknown dimension"}


def _weights_for(task_type: str) -> dict[str, int]:
    return TASK_WEIGHTS.get(task_type, _DEFAULT_WEIGHTS)


def _eligible(model: AIModel) -> bool:
    if model.approval_status == "rejected":
        return False
    if model.availability == "unavailable":
        return False
    return True


def compare_models(db: Session, *, organization_id: UUID, description: str,
                   model_ids: list[UUID] | None = None, limit: int = 20) -> dict:
    """Compare the tenant's registered models for a natural-language task description."""
    req = analyze_task(description)
    stmt = select(AIModel).where(AIModel.organization_id == organization_id)
    if model_ids:
        stmt = stmt.where(AIModel.id.in_(model_ids))
    models = db.execute(stmt).scalars().all()
    providers = {p.id: p for p in db.execute(
        select(AIProvider).where(AIProvider.organization_id == organization_id)).scalars().all()}
    health = registry.provider_health_map(db, organization_id=organization_id,
                                          provider_ids={m.provider_id for m in models})
    prices = [Decimal(m.input_price_per_million) for m in models
              if m.price_verified_at is not None and m.input_price_per_million is not None]
    perfs = [Decimal(m.performance_score) for m in models if m.performance_score is not None]
    max_price = max(prices) if prices else None
    max_perf = max(perfs) if perfs else None
    weights = _weights_for(req.task_type)

    entries = []
    for m in models:
        provider = providers.get(m.provider_id)
        local = _is_local_provider(provider)
        dims = [_score_dimension(k, m, req, health=health.get(m.provider_id), max_price=max_price,
                                 max_perf=max_perf, local=local) for k in weights]
        applicable = [d for d in dims if d["score"] is not None]
        total_w = sum(weights[d["key"]] for d in applicable)
        if total_w:
            suitability = round(sum(weights[d["key"]] * d["score"] for d in applicable) / total_w * 100, 2)
        else:
            suitability = None
        evidence_class = classify_evidence(m.performance_source) if m.performance_score is not None else "estimated_suitability"
        entries.append({
            "model_id": str(m.id),
            "provider_id": str(m.provider_id),
            "provider_name": provider.name if provider else None,
            "name": m.name,
            "model_identifier": m.model_identifier,
            "version": m.version,
            "categories": list(m.categories or []),
            "capabilities": list(m.capabilities or []),
            "context_window": m.context_window,
            "max_output_tokens": m.max_output_tokens,
            "modalities": list(m.modalities or []),
            "output_modalities": list(m.output_modalities or []),
            "supports_tools": m.supports_tools,
            "supports_structured_output": m.supports_structured_output,
            "supports_reasoning": m.supports_reasoning,
            "pricing": {
                "input_price_per_million": str(m.input_price_per_million) if m.input_price_per_million is not None else None,
                "output_price_per_million": str(m.output_price_per_million) if m.output_price_per_million is not None else None,
                "currency": m.price_currency,
                "source": m.price_source,
                "verified_at": m.price_verified_at.isoformat() if m.price_verified_at else None,
            },
            "availability": m.availability,
            "provider_health": health.get(m.provider_id),
            "approval_status": m.approval_status,
            "official_source_url": m.official_source_url,
            "performance": {
                "score": str(m.performance_score) if m.performance_score is not None else None,
                "source": m.performance_source,
                "evidence_class": evidence_class,
            },
            "local_provider": local,
            "eligible": _eligible(m),
            "estimated_task_suitability": suitability,
            "suitability_is_estimate": True,
            "dimensions": dims,
        })

    # Privacy requirement: prefer local endpoints when the task demands privacy.
    if req.privacy_requirement == "high":
        for e in entries:
            if not e["local_provider"]:
                e["eligible"] = False
                e["privacy_note"] = "task requires privacy; only local endpoints are eligible"
            else:
                e["privacy_note"] = "local endpoint satisfies the privacy requirement"
    else:
        for e in entries:
            e["privacy_note"] = "standard privacy requirement"

    entries.sort(key=lambda e: (0 if e["eligible"] else 1,
                                -(e["estimated_task_suitability"] if e["estimated_task_suitability"] is not None else -1),
                                e["name"] or ""))
    entries = entries[:limit]
    recommended = next((e["model_id"] for e in entries if e["eligible"] and e["estimated_task_suitability"] is not None), None)
    return {
        "task_requirements": asdict(req),
        "scoring_method": SCORING_METHOD,
        "models": entries,
        "recommended_model_id": recommended,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def select_model(db: Session, *, organization_id: UUID, description: str, mode: str = "auto",
                 model_id: UUID | None = None) -> dict:
    """Manual or automatic selection. Manual: the operator names the model. Auto: highest suitability."""
    if mode not in ("auto", "manual"):
        raise ValueError(f"unknown selection mode: {mode}")
    req = analyze_task(description)
    if mode == "manual":
        if model_id is None:
            raise ValueError("manual selection requires model_id")
        m = db.execute(select(AIModel).where(AIModel.organization_id == organization_id,
                                             AIModel.id == model_id)).scalar_one_or_none()
        if m is None:
            raise LookupError("model not found")
        return {
            "mode": "manual",
            "chosen_model_id": str(m.id),
            "chosen_model_name": m.name,
            "reason": "manual selection by the operator; no automatic ranking applied",
            "task_requirements": asdict(req),
            "comparison": None,
        }
    comparison = compare_models(db, organization_id=organization_id, description=description)
    chosen = comparison["recommended_model_id"]
    if chosen is None:
        return {"mode": "auto", "chosen_model_id": None, "chosen_model_name": None,
                "reason": "no eligible model with registered data matched the task requirements",
                "task_requirements": asdict(req), "comparison": comparison}
    entry = next(e for e in comparison["models"] if e["model_id"] == chosen)
    return {
        "mode": "auto",
        "chosen_model_id": chosen,
        "chosen_model_name": entry["name"],
        "reason": (f"highest estimated task suitability ({entry['estimated_task_suitability']}) among eligible "
                   f"models for task type '{req.task_type}' (estimate, not a benchmark result)"),
        "task_requirements": asdict(req),
        "comparison": comparison,
    }
