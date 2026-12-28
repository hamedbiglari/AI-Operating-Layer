import pytest
from pydantic import ValidationError

from app.schemas.entity_merge import EntityMergeCreate


def _valid_payload(notes: str) -> dict:
    return {
        "target_entity_id": "00000000-0000-0000-0000-000000000001",
        "preview_token": "a" * 64,
        "confirm_merge": True,
        "notes": notes,
    }


@pytest.mark.parametrize(
    ("notes", "expected"),
    [
        ("keep this", "keep this"),
        ("  keep this  ", "keep this"),
        ("\n  keep this\t", "keep this"),
    ],
)
def test_entity_merge_create_strips_surrounding_whitespace(notes, expected):
    merge = EntityMergeCreate(**_valid_payload(notes))

    assert merge.notes == expected


@pytest.mark.parametrize("notes", ["   ", "\n\t "])
def test_entity_merge_create_rejects_whitespace_only_notes(notes):
    with pytest.raises(ValidationError) as exc_info:
        EntityMergeCreate(**_valid_payload(notes))

    assert any(
        error["loc"] == ("notes",)
        and "non-blank merge note is required" in error["msg"].lower()
        for error in exc_info.value.errors()
    )


def test_entity_merge_create_rejects_empty_notes():
    with pytest.raises(ValidationError) as exc_info:
        EntityMergeCreate(**_valid_payload(""))

    assert any(error["loc"] == ("notes",) for error in exc_info.value.errors())
