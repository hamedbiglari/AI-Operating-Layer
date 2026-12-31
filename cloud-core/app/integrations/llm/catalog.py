"""Bounded, non-billable model-catalog checks used by provider adapters."""
from __future__ import annotations

from typing import Any

MAX_MODEL_CATALOG_PAGES = 20


def fetch_cursor_model_catalog(
    client: Any,
    url: str,
    headers: dict[str, str],
    *,
    cursor_param: str = "after",
) -> dict[str, Any]:
    """Read a paginated ``data: [{id}]`` model catalog.

    Pagination is followed only when the provider explicitly reports more
    results and supplies a cursor. The hard page limit keeps a user-triggered
    account check bounded; models outside an incomplete catalog stay unknown.
    """
    model_ids: set[str] = set()
    model_aliases: set[str] = set()
    cursor: str | None = None
    requested_cursors: set[str] = set()

    for page in range(MAX_MODEL_CATALOG_PAGES):
        params = {cursor_param: cursor} if cursor else None
        response = client.get(url, headers=headers, params=params)
        if response.status_code != 200:
            result = "FAIL" if page == 0 else "PARTIAL"
            message = (f"Provider answered HTTP {response.status_code}" if page == 0
                       else "Authenticated, but a later model-list page could not be read")
            return {"result": result, "http_status": response.status_code, "message": message,
                    "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}

        try:
            payload = response.json()
        except ValueError:
            return {"result": "PARTIAL", "http_status": 200,
                    "message": "Authenticated, but the model list was unreadable",
                    "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            return {"result": "PARTIAL", "http_status": 200,
                    "message": "Authenticated, but the model list had an unexpected format",
                    "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}

        for item in payload["data"]:
            model_id = item.get("id") if isinstance(item, dict) else None
            if not isinstance(model_id, str) or not model_id.strip():
                return {"result": "PARTIAL", "http_status": 200,
                        "message": "Authenticated, but the model list had invalid entries",
                        "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}
            model_ids.add(model_id.strip())
            aliases = item.get("aliases") if isinstance(item, dict) else None
            if isinstance(aliases, list):
                model_aliases.update(alias.strip() for alias in aliases
                                     if isinstance(alias, str) and alias.strip())

        has_more_value = payload.get("has_more")
        next_cursor = payload.get("last_id") or payload.get("next_cursor")
        # A terminal page can still include its last_id. When the provider
        # exposes has_more, that boolean is authoritative; only cursor-only
        # providers use the presence of a next cursor to indicate pagination.
        if has_more_value is False or (has_more_value is None and not next_cursor):
            return {"result": "PASS", "http_status": 200,
                    "message": f"Authenticated; {len(model_ids)} models listed",
                    "model_ids": model_ids, "model_aliases": model_aliases, "complete": True}
        if has_more_value not in (True, None):
            return {"result": "PARTIAL", "http_status": 200,
                    "message": "Authenticated, but the model catalog pagination was incomplete",
                    "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in requested_cursors:
            return {"result": "PARTIAL", "http_status": 200,
                    "message": "Authenticated, but the model catalog pagination was incomplete",
                    "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}
        requested_cursors.add(next_cursor)
        cursor = next_cursor

    return {"result": "PARTIAL", "http_status": 200,
            "message": "Authenticated, but the model catalog exceeded the safe page limit",
            "model_ids": model_ids, "model_aliases": model_aliases, "complete": False}


def check_selected_models(catalog: dict[str, Any], selected_models: list[str]) -> tuple[list[dict[str, str]], str]:
    """Match configured IDs and provider-declared aliases; never infer by prefix."""
    ids = catalog.get("model_ids") if isinstance(catalog.get("model_ids"), set) else set()
    aliases = catalog.get("model_aliases") if isinstance(catalog.get("model_aliases"), set) else set()
    complete = catalog.get("complete") is True
    checks: list[dict[str, str]] = []
    for model in sorted({value.strip() for value in selected_models if isinstance(value, str) and value.strip()}):
        if model in ids or model in aliases:
            state = "listed"
        else:
            state = "not_listed" if complete else "unverified"
        checks.append({"model": model, "status": state})

    if not checks:
        compatibility = "no_models_selected"
    elif all(row["status"] == "listed" for row in checks):
        compatibility = "verified"
    elif all(row["status"] == "not_listed" for row in checks):
        compatibility = "mismatch"
    elif all(row["status"] == "unverified" for row in checks):
        compatibility = "unverified"
    elif any(row["status"] == "unverified" for row in checks):
        compatibility = "partial"
    else:
        compatibility = "mismatch"
    return checks, compatibility
