"""Fixture-based tests for publication integrity verification providers (section 20.3).

No network: classification functions are pure and exercised with verified
fixture shapes. Live provider calls are not claimed as executed here.
"""
from datetime import date

import httpx

from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.integrations.publication_integrity.base import ProviderOutcome, VerificationQuery
from app.integrations.publication_integrity.crossref import classify_crossref_work, CrossrefProvider
from app.integrations.publication_integrity.europe_pmc import EuropePmcProvider, classify_europepmc_record
from app.integrations.publication_integrity.pubmed import PubMedProvider, classify_pubmed_summary
from app.integrations.publication_integrity.aggregate import aggregate


def test_crossref_retraction_notice_is_retracted():
    work = {"updated-by": [{"type": "retraction", "DOI": "10.1000/notice"}]}
    out = classify_crossref_work(work)
    assert out.available is True
    assert out.status is S.RETRACTED
    assert out.retraction_notice_url == "https://doi.org/10.1000/notice"


def test_crossref_correction_is_corrected():
    out = classify_crossref_work({"updated-by": [{"type": "correction"}]})
    assert out.status is S.CORRECTED


def test_crossref_expression_of_concern():
    out = classify_crossref_work({"update-to": [{"type": "expression-of-concern"}]})
    assert out.status is S.EXPRESSION_OF_CONCERN


def test_crossref_no_notice_is_not_retracted():
    out = classify_crossref_work({"title": ["A paper"]})
    assert out.status is S.NOT_RETRACTED
    assert out.available is True


def test_crossref_retraction_wins_over_correction():
    work = {"updated-by": [
        {"type": "correction"},
        {"type": "retraction", "DOI": "10.1000/retraction", "updated": {"date-parts": [[2012, 6, 28]]}},
        {"type": "correction", "DOI": "10.1000/correction", "updated": {"date-parts": [[2013, 1, 3]]}},
    ]}
    result = classify_crossref_work(work)
    assert result.status is S.RETRACTED
    assert result.retraction_notice_url == "https://doi.org/10.1000/retraction"
    assert result.retraction_date == date(2012, 6, 28)


def test_europe_pmc_retracted_publication():
    out = classify_europepmc_record({
        "pubTypeList": {"pubType": ["Retracted Publication"]},
        "commentCorrectionList": {"commentCorrection": [{"source": "MED", "id": "55555", "type": "Retraction in"}]},
    })
    assert out.status is S.RETRACTED
    assert out.retraction_notice_url == "https://pubmed.ncbi.nlm.nih.gov/55555/"


def test_europe_pmc_expression_of_concern():
    out = classify_europepmc_record({"pubTypeList": {"pubType": ["Expression of Concern"]}})
    assert out.status is S.EXPRESSION_OF_CONCERN


def test_europe_pmc_plain_article_not_retracted():
    out = classify_europepmc_record({"pubTypeList": {"pubType": ["Journal Article"]}})
    assert out.status is S.NOT_RETRACTED


def test_pubmed_retracted_publication():
    out = classify_pubmed_summary({"pubtype": ["Retracted Publication", "Journal Article"]})
    assert out.status is S.RETRACTED


def test_pubmed_plain_article_not_retracted():
    out = classify_pubmed_summary({"pubtype": ["Journal Article"]})
    assert out.status is S.NOT_RETRACTED


def test_missing_publication_types_do_not_clear_a_source():
    for classify in (classify_europepmc_record, classify_pubmed_summary):
        outcome = classify({"title": "Incomplete provider metadata"})
        assert outcome.available is True
        assert outcome.status is S.STATUS_UNKNOWN
        assert outcome.notes == "missing_publication_types"


def test_europe_pmc_requests_core_metadata_for_the_exact_pubmed_record(monkeypatch):
    def get(url, *, params, **kwargs):
        assert params["resultType"] == "core"
        assert params["query"] == "EXT_ID:12345 AND SRC:MED"
        record = {"id": "12345", "source": "MED", "pubTypeList": {"pubType": ["Retracted Publication"]}}
        return httpx.Response(200, request=httpx.Request("GET", url), json={"resultList": {"result": [record]}})

    monkeypatch.setattr(httpx, "get", get)
    assert EuropePmcProvider().verify(VerificationQuery(pmid="12345")).status is S.RETRACTED


def test_europe_pmc_ignores_a_record_from_another_database(monkeypatch):
    def get(url, **kwargs):
        record = {"id": "12345", "source": "AGR", "pubTypeList": {"pubType": ["Journal Article"]}}
        return httpx.Response(200, request=httpx.Request("GET", url), json={"resultList": {"result": [record]}})

    monkeypatch.setattr(httpx, "get", get)
    result = EuropePmcProvider().verify(VerificationQuery(pmid="12345"))
    assert result.status is S.STATUS_UNKNOWN
    assert result.notes == "no_matching_record"


def test_pubmed_sends_the_required_database_for_summary(monkeypatch):
    def get(url, *, params, **kwargs):
        assert params == {"db": "pubmed", "id": "12345", "retmode": "json"}
        return httpx.Response(200, request=httpx.Request("GET", url), json={
            "result": {"12345": {"pubtype": ["Retracted Publication"]}},
        })

    monkeypatch.setattr(httpx, "get", get)
    assert PubMedProvider().verify(VerificationQuery(pmid="12345")).status is S.RETRACTED


def test_aggregate_all_not_retracted_is_not_retracted():
    out = aggregate([
        ProviderOutcome(provider="crossref", available=True, status=S.NOT_RETRACTED),
        ProviderOutcome(provider="europe_pmc", available=True, status=S.NOT_RETRACTED),
    ])
    assert out.status is S.NOT_RETRACTED


def test_aggregate_retraction_wins_and_records_conflict():
    out = aggregate([
        ProviderOutcome(provider="crossref", available=True, status=S.NOT_RETRACTED),
        ProviderOutcome(provider="pubmed", available=True, status=S.RETRACTED),
    ])
    assert out.status is S.RETRACTED
    assert out.supporting_evidence["conflict"] is True


def test_aggregate_no_available_provider_is_verification_failed():
    out = aggregate([
        ProviderOutcome(provider="crossref", available=False, status=S.STATUS_UNKNOWN),
    ])
    assert out.available is False
    assert out.status is S.VERIFICATION_FAILED


def test_aggregate_conflicting_non_retracted_routes_to_manual_review():
    out = aggregate([
        ProviderOutcome(provider="crossref", available=True, status=S.CORRECTED),
        ProviderOutcome(provider="europe_pmc", available=True, status=S.NOT_RETRACTED),
    ])
    assert out.status is S.MANUAL_REVIEW_REQUIRED


def test_crossref_provider_without_doi_is_unavailable_not_not_retracted():
    out = CrossrefProvider().verify(VerificationQuery(title="No DOI here"))
    assert out.available is False
    assert out.status is S.STATUS_UNKNOWN
    assert out.notes == "no_doi"
