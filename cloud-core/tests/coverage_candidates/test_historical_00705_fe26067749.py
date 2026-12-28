"""Focused contract tests for telemetry sorting helpers."""

import pytest
from pydantic import ValidationError

from app.api.v1.telemetry import _sort, content_stats_sortable_fields
from app.schemas.common import SortDirection, SortParams, sortable_fields
from app.models.content_view_daily import ContentViewDaily


def test_sort_preserves_requested_field_and_direction() -> None:
    result = _sort("path", "asc")

    assert isinstance(result, SortParams)
    assert result.sort_by == "path"
    assert result.sort_dir is SortDirection.ASC


def test_sort_preserves_missing_sort_values() -> None:
    result = _sort(None, None)

    assert result.sort_by is None
    assert result.sort_dir is None


def test_sort_rejects_invalid_direction() -> None:
    with pytest.raises(ValidationError):
        _sort("path", "sideways")


def test_sort_rejects_field_longer_than_schema_limit() -> None:
    with pytest.raises(ValidationError):
        _sort("x" * 65, "asc")


def test_content_stats_sortable_fields_returns_sorted_allow_list() -> None:
    result = content_stats_sortable_fields(current_user=None)
    fields = result["fields"]
    allow_list = sortable_fields(ContentViewDaily)

    assert isinstance(fields, list)
    assert fields == sorted(fields)
    assert fields == sorted(allow_list)
    assert {"path", "view_date", "total_views", "human_views", "ai_crawler_views"} <= set(fields)
    assert "organization_id" not in fields
    assert "id" not in fields
