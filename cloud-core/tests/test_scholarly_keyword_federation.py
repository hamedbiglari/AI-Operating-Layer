from unittest.mock import Mock

from app.integrations.research.scholarly import ProviderUnavailable, ScholarlyRecord
from app.integrations.web_search.keyword_federation import ScholarlyKeywordSearch


def test_federation_normalizes_identifiers_and_combines_provider_provenance():
    provider = ScholarlyKeywordSearch(requested_depth=4)
    crossref = Mock()
    crossref.search.return_value = [
        ScholarlyRecord("crossref", "a", "Primary title", doi="10.1000/a b", abstract="Summary"),
        ScholarlyRecord("crossref", "b", "Plain HTTP", landing_url="http://library.example/item"),
        ScholarlyRecord("crossref", "c", "Invalid host", landing_url="https://[invalid"),
    ]
    pubmed = Mock()
    pubmed.search.return_value = [
        ScholarlyRecord("pubmed", "a", "Alternate title", doi="10.1000/a b"),
        ScholarlyRecord("pubmed", "b", "Indexed paper", pmid="1234"),
    ]
    unavailable = Mock()
    unavailable.name = "europepmc"
    unavailable.search.side_effect = ProviderUnavailable("temporarily offline")
    provider.catalogs = (crossref, pubmed, unavailable)

    first = provider.search(query="research", count=1, offset=0, country="ALL", search_lang="en")
    second = provider.search(query="research", count=1, offset=1, country="ALL", search_lang="en")

    assert first.more_results_available is True
    assert first.items == [{
        "url": "https://doi.org/10.1000/a%20b",
        "title": "Primary title", "snippet": "Summary",
        "providers": ["crossref", "pubmed"], "position": 1,
    }]
    assert second.more_results_available is False
    assert second.items == [{
        "url": "https://pubmed.ncbi.nlm.nih.gov/1234/",
        "title": "Indexed paper", "snippet": "", "providers": ["pubmed"], "position": 1,
    }]
    for catalog in provider.catalogs:
        catalog.search.assert_called_once_with("research", limit=4)
    assert provider.take_warnings() == [
        ("provider_unavailable", "europepmc: temporarily offline"),
    ]
    assert provider.take_warnings() == []


def test_federation_reports_provider_window_when_duplicates_leave_results_short():
    provider = ScholarlyKeywordSearch(requested_depth=3)
    provider.per_catalog_limit = 2
    catalog = Mock()
    record = ScholarlyRecord("crossref", "a", "Paper", landing_url="https://library.example/item")
    catalog.search.return_value = [record, record]
    provider.catalogs = (catalog,)

    page = provider.search(query="research", count=3, offset=0, country="ALL", search_lang="en")

    catalog.search.assert_called_once_with("research", limit=2)
    assert page.more_results_available is False
    assert [item["url"] for item in page.items] == ["https://library.example/item"]
    assert page.items[0]["providers"] == ["crossref"]
    assert provider.take_warnings() == [
        ("provider_limit", "Scholarly catalog result window reached."),
    ]
