import pytest
from fastapi import HTTPException

from app.models.enums import ResearchMode
from app.services.federated_research_service import _mode, canonical_title


@pytest.mark.parametrize("expected", tuple(ResearchMode))
def test_mode_returns_the_matching_enum_member(expected: ResearchMode) -> None:
    assert _mode(expected.value) is expected


@pytest.mark.parametrize("value", ["vibes", "", "EXPLORATORY", " exploratory "])
def test_mode_rejects_invalid_values_with_allowed_modes(value: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        _mode(value)

    assert exc_info.value.status_code == 422
    prefix, separator, choices = exc_info.value.detail.partition(": ")
    assert (prefix, separator) == ("mode must be one of", ": ")
    assert choices.split(", ") == [mode.value for mode in ResearchMode]


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("  \u00c9tude:  Mannitol\u2014A Trial, 2024! ", "etude mannitola trial 2024"),
        ("Mannitol-A Trial", "mannitol a trial"),
        (None, None),
        ("", None),
        (" \t!? ", None),
    ],
)
def test_canonical_title_normalizes_or_returns_no_key(
    title: str | None, expected: str | None
) -> None:
    assert canonical_title(title) == expected
