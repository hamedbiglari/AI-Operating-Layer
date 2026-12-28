from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.citation_resolver import format_reference


def make_source(**overrides):
    fields = {
        "id": uuid4(),
        "metadata_": {},
        "title": None,
        "source_type": "scientific_paper",
        "publisher": None,
        "publication_date": None,
        "doi": None,
        "pmid": None,
        "isbn": None,
        "url": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_formats_stored_metadata_and_reports_used_fields():
    source = make_source(
        title="  Study title  ",
        metadata_={"authors": ["Ada Lovelace", "Grace Hopper"], "journal": "Journal of Tests",
                   "year": 2020, "volume": "12", "issue": "3", "pages": "45-51"},
        publication_date=date(2021, 4, 5), doi="10.1234/example",
    )

    text, audit = format_reference(source)

    assert text == "Ada Lovelace, Grace Hopper. Study title. Journal of Tests. 2021;12(3):45-51. doi:10.1234/example"
    assert audit == {
        "fields_used": {"authors": "Ada Lovelace, Grace Hopper", "title": "Study title",
                        "container": "Journal of Tests", "year": 2021, "volume": "12",
                        "issue": "3", "pages": "45-51", "doi": "10.1234/example"},
        "source_kind": "scientific_paper",
    }


def test_uses_container_title_and_publisher_fallbacks():
    source = make_source(metadata_={"container_title": "Proceedings"}, publisher="Publisher")
    text, audit = format_reference(source)
    assert text == "Proceedings."
    assert audit["fields_used"]["container"] == "Proceedings"

    source = make_source(publisher="Publisher")
    text, audit = format_reference(source)
    assert text == "Publisher."
    assert audit["fields_used"]["container"] == "Publisher"


def test_omits_missing_metadata_and_uses_record_placeholder_when_empty():
    source = make_source(title="  ")
    text, audit = format_reference(source)
    assert text == f"[source record {source.id} — no bibliographic metadata stored]"
    assert audit == {"fields_used": {}, "source_kind": "scientific_paper"}


def test_author_strings_are_split_and_more_than_six_use_et_al():
    source = make_source(metadata_={"authors": " A; B ; C; D; E; F; G "})
    text, audit = format_reference(source)
    assert text == "A, B, C, D, E, F, et al."
    assert audit["fields_used"]["authors"] == "A, B, C, D, E, F, et al"


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"year": 2022}, "2022."),
        ({"year": 2022, "volume": "8"}, "2022;8."),
        ({"year": 2022, "volume": "8", "issue": "2"}, "2022;8(2)."),
        ({"year": 2022, "pages": "10-19"}, "2022:10-19."),
        ({"volume": "8", "issue": "2", "pages": "10-19"}, None),
    ],
)
def test_date_volume_issue_and_pages_are_included_only_when_supported(meta, expected):
    source = make_source(metadata_=meta)
    text, audit = format_reference(source)
    assert text == (expected if expected is not None else f"[source record {source.id} — no bibliographic metadata stored]")
    if "year" not in meta:
        assert not {"volume", "issue", "pages"} & audit["fields_used"].keys()


def test_source_date_takes_precedence_over_metadata_year():
    text, audit = format_reference(make_source(
        publication_date=date(2023, 7, 1), metadata_={"year": 1999}))
    assert text == "2023."
    assert audit["fields_used"]["year"] == 2023


def test_identifier_priority_is_doi_then_pmid_then_isbn_then_url():
    source = make_source(doi="10.1/doi", pmid="123", isbn="978-x", url="https://example.test")
    assert format_reference(source)[0] == "doi:10.1/doi"
    source.doi = None
    assert format_reference(source)[0] == "PMID:123"
    source.pmid = None
    assert format_reference(source)[0] == "ISBN:978-x"
    source.isbn = None
    assert format_reference(source)[0] == "https://example.test"


def test_url_includes_access_date_only_when_url_is_the_selected_identifier():
    source = make_source(url="https://example.test", metadata_={"accessed_at": "2024-01-02"})
    text, audit = format_reference(source)
    assert text == "https://example.test [accessed 2024-01-02]"
    assert audit["fields_used"] == {"url": "https://example.test", "accessed_at": "2024-01-02"}

    source.doi = "10.1/doi"
    text, audit = format_reference(source)
    assert text == "doi:10.1/doi"
    assert "accessed_at" not in audit["fields_used"]


def test_title_punctuation_and_source_kind_value_are_preserved():
    source = make_source(title="A question?", source_type=SimpleNamespace(value="book"))
    text, audit = format_reference(source)
    assert text == "A question?"
    assert audit["source_kind"] == "book"
