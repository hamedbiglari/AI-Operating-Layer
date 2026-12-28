"""Multilingual concept equivalence detection (master prompt section 21).

A knowledge object must not be duplicated merely because the same concept appears in
another language or under an alias. Equivalence is decided deterministically on a
normalized key (Unicode NFC, casefold, Arabic/Persian letter unification, diacritic /
tatweel / ZWNJ removal, punctuation folding) — never on a model's guess. Persian,
English and Arabic spellings of one concept therefore resolve to the same key.
"""
from __future__ import annotations

import re
import unicodedata
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entity import Entity
from app.models.knowledge_object import KnowledgeObject

# Arabic / Persian letter unification so the same word typed either way matches.
_LETTER_FOLD = str.maketrans({
    "ي": "ی", "ى": "ی", "ئ": "ی", "ك": "ک",
    "ة": "ه", "ۀ": "ه",
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ؤ": "و",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
})
# Harakat, tatweel, ZWNJ/ZWJ and bidi marks carry no concept meaning.
_INVISIBLE = re.compile("[\u064B-\u065F\u0670\u0640\u200c\u200d\u200e\u200f\ufeff]")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def normalize_concept_name(value: str | None) -> str:
    """A language-tolerant comparison key for a concept name."""
    if not value:
        return ""
    text = unicodedata.normalize("NFC", str(value)).casefold()
    text = text.translate(_LETTER_FOLD)
    text = _INVISIBLE.sub("", text)
    text = _PUNCT.sub(" ", text)
    return " ".join(text.split())


def _slug_key(value: str | None) -> str:
    return normalize_concept_name(value).replace(" ", "-")


def _out(obj: KnowledgeObject, *, matched_on: str, matched_value: str) -> dict:
    return {
        "knowledge_object_id": str(obj.id),
        "canonical_name": obj.canonical_name,
        "slug": obj.slug,
        "language": obj.language,
        "matched_on": matched_on,
        "matched_value": matched_value,
    }


def find_equivalents(
    db: Session,
    *,
    organization_id: UUID,
    name: str | None = None,
    knowledge_object_id: UUID | None = None,
    exclude_id: UUID | None = None,
) -> list[dict]:
    """Knowledge objects in this tenant that already cover the same concept.

    Matches the normalized canonical name, the slug, and any Entity alias on the
    object (aliases are how another language's spelling is recorded).
    """
    if name is None and knowledge_object_id is None:
        return []
    key = normalize_concept_name(name)
    slug_key = _slug_key(name) if name else None
    if not key and knowledge_object_id is not None:
        obj = db.get(KnowledgeObject, knowledge_object_id)
        if obj is None or obj.organization_id != organization_id:
            return []
        key = normalize_concept_name(obj.canonical_name)
        slug_key = obj.slug
    if not key:
        return []

    exclude = str(exclude_id) if exclude_id else None
    matches: dict[str, dict] = {}
    objects = db.execute(select(KnowledgeObject).where(
        KnowledgeObject.organization_id == organization_id)).scalars().all()
    for obj in objects:
        if exclude and str(obj.id) == exclude:
            continue
        if normalize_concept_name(obj.canonical_name) == key:
            matches.setdefault(str(obj.id), _out(obj, matched_on="canonical_name", matched_value=obj.canonical_name))
        elif slug_key and obj.slug == slug_key:
            matches.setdefault(str(obj.id), _out(obj, matched_on="slug", matched_value=obj.slug))

    entities = db.execute(select(Entity).where(
        Entity.organization_id == organization_id,
        Entity.merged_into_entity_id.is_(None),
        Entity.aliases.isnot(None),
    )).scalars().all()
    by_id = {str(o.id): o for o in objects}
    for ent in entities:
        if exclude and str(ent.knowledge_object_id) == exclude:
            continue
        for alias in (ent.aliases or []):
            if not isinstance(alias, str):
                continue
            if normalize_concept_name(alias) == key:
                obj = by_id.get(str(ent.knowledge_object_id))
                if obj is not None:
                    matches.setdefault(str(obj.id), _out(obj, matched_on="entity_alias", matched_value=alias))
                break
    return list(matches.values())


def equivalents_out(name: str | None, matches: list[dict]) -> dict:
    return {
        "name": name,
        "normalized": normalize_concept_name(name),
        "equivalent_count": len(matches),
        "equivalents": matches,
        "rule": "normalized canonical name, slug or entity alias (NFC, casefold, Arabic/Persian letter fold)",
    }
