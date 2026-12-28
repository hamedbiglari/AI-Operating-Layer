import pytest

from app.services.citation_resolver import _authors, compress


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {"authors": None},
        {"authors": ""},
        {"authors": []},
        {"authors": ["", "   "]},
        {"authors": ("", "  ")},
    ],
)
def test_authors_returns_none_when_no_usable_authors(meta: dict) -> None:
    assert _authors(meta) is None


@pytest.mark.parametrize(
    ("authors", "expected"),
    [
        ("Ada Lovelace", "Ada Lovelace"),
        (" Ada Lovelace ; ; Grace Hopper ; ", "Ada Lovelace, Grace Hopper"),
        ("A; B; C; D; E; F", "A, B, C, D, E, F"),
        ("A; B; C; D; E; F; G", "A, B, C, D, E, F, et al"),
        ("; ;", "; ;"),
        ("   ", ""),
    ],
)
def test_authors_normalizes_semicolon_strings_and_applies_vancouver_limit(
    authors: str, expected: str
) -> None:
    assert _authors({"authors": authors}) == expected


@pytest.mark.parametrize(
    ("authors", "expected"),
    [
        ([" Ada ", "", "Grace", "  "], "Ada, Grace"),
        ([1, " 2 "], "1, 2"),
        (("A", "B", "C", "D", "E", "F"), "A, B, C, D, E, F"),
        (["A", "B", "C", "D", "E", "F", "G"], "A, B, C, D, E, F, et al"),
        (["A", "B", "", "C", "D", "E", "F", "  "], "A, B, C, D, E, F"),
    ],
)
def test_authors_normalizes_iterable_names_and_applies_limit(
    authors: list[object] | tuple[object, ...], expected: str
) -> None:
    assert _authors({"authors": authors}) == expected


@pytest.mark.parametrize(
    ("numbers", "expected"),
    [
        pytest.param([], "", id="empty"),
        pytest.param([6], "6", id="singleton"),
        pytest.param([1, 3, 5], "1,3,5", id="gaps-remain"),
        pytest.param([4, 5], "4,5", id="pair-stays-expanded"),
        pytest.param([1, 2], "1,2", id="pair-boundary"),
        pytest.param([1, 2, 3], "1–3", id="triple-boundary"),
        pytest.param([1, 2, 3, 7, 8], "1–3,7,8", id="range-before-pair"),
        pytest.param([1, 2, 3, 4, 5], "1–5", id="single-long-range"),
        pytest.param(
            [12, 4, 11, 3, 2, 10, 3, 12],
            "2–4,10–12",
            id="unsorted-duplicates-and-final-range",
        ),
        pytest.param([6, 6, 6], "6", id="duplicates-collapse-to-singleton"),
        pytest.param([1, 2, 3, 7, 8, 9, 12], "1–3,7–9,12", id="multiple-ranges"),
        pytest.param([0, 1, 2, 5], "0–2,5", id="zero-boundary"),
        pytest.param([-2, -1, 0, 2], "-2–0,2", id="negative-boundary"),
    ],
)
def test_compress_formats_vancouver_citation_numbers(
    numbers: list[int], expected: str
) -> None:
    assert compress(numbers) == expected


def test_compress_does_not_mutate_input() -> None:
    numbers = [3, 1, 2, 2]
    assert compress(numbers) == "1–3"
    assert numbers == [3, 1, 2, 2]
