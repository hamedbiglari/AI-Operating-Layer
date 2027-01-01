"""Unit tests for reference auditing, with database results isolated."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.services.knowledge_consistency_service import _reference_lists


@pytest.mark.parametrize("case", [
    "valid", "dangling", "uncited", "missing_source", "wrong_counts",
    "unavailable_evidence", "empty_publication",
])
def test_reference_audit_reports_specific_inconsistencies(case):
    source_id = uuid4()
    sentence_id = uuid4()
    publication = SimpleNamespace(
        id=uuid4(), publication_version=2, reference_count=1, sentence_count=1,
    )
    references = [SimpleNamespace(reference_number=1, source_id=source_id)]
    sentence = SimpleNamespace(
        id=sentence_id, citation_numbers=[1], resolved=True,
        kind="factual", evidence_unavailable=False,
    )
    sentences = [sentence]
    sentence_sources = [SimpleNamespace(source_id=source_id)]
    missing_source = uuid4()
    if case == "dangling":
        sentence.citation_numbers = [2]
    elif case == "uncited":
        sentence.citation_numbers = []
    elif case == "missing_source":
        sentence_sources = [SimpleNamespace(source_id=missing_source)]
    elif case == "wrong_counts":
        publication.reference_count = 2
        publication.sentence_count = 2
    elif case == "unavailable_evidence":
        sentence.citation_numbers = None
        sentence.evidence_unavailable = True
    elif case == "empty_publication":
        references = []
        sentences = []
        sentence_sources = []
        publication.reference_count = 0
        publication.sentence_count = 0

    db = Mock()
    db.scalar.return_value = publication
    db.scalars.side_effect = [
        Mock(**{"all.return_value": rows})
        for rows in (references, sentences, sentence_sources)
    ]
    result = _reference_lists(db, uuid4(), uuid4())

    assert result["available"] is True
    assert result["publication_id"] == str(publication.id)
    assert result["publication_version"] == 2
    assert result["reference_rows"] == len(references)
    assert result["consistent"] is (case in {
        "valid", "unavailable_evidence", "empty_publication",
    })
    assert result["dangling_citations"] == (
        [{"sentence_id": str(sentence_id), "number": 2}]
        if case == "dangling" else []
    )
    assert result["uncited_required_sentences"] == (
        [str(sentence_id)] if case == "uncited" else []
    )
    assert result["sentence_sources_without_reference"] == (
        [str(missing_source)] if case == "missing_source" else []
    )
    assert result["reference_count_matches"] is (case != "wrong_counts")
    assert result["sentence_count_matches"] is (case != "wrong_counts")
    assert db.scalars.call_count == (2 if case == "empty_publication" else 3)
    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.flush.assert_not_called()


def test_content_audit_without_claims_is_consistent():
    from app.services.knowledge_consistency_service import _content_citations

    db = Mock()
    db.scalars.return_value.all.return_value = []
    result = _content_citations(db, uuid4(), uuid4())
    assert result == {
        "claims": 0, "claims_with_evidence": 0,
        "claims_without_evidence": [], "evidence_linked": 0,
        "orphan_evidence_links": 0, "orphan_evidence_sources": 0,
        "consistent": True,
    }
    db.execute.assert_not_called()


def test_consistency_audit_rejects_missing_topic():
    from fastapi import HTTPException
    from app.services.knowledge_consistency_service import verify_knowledge_consistency

    db = Mock()
    db.scalar.return_value = None
    with pytest.raises(HTTPException) as exc:
        verify_knowledge_consistency(
            db, organization_id=uuid4(), knowledge_object_id=uuid4(),
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "Knowledge object not found"
    db.scalars.assert_not_called()
    db.execute.assert_not_called()


@pytest.mark.parametrize("linked", [False, True])
def test_claim_audit_without_evidence_identifiers(linked):
    from app.services.knowledge_consistency_service import _content_citations

    claim_id = uuid4()
    db = Mock()
    db.scalars.return_value.all.return_value = [claim_id]
    db.execute.return_value.all.return_value = [(claim_id, None)] if linked else []
    result = _content_citations(db, uuid4(), uuid4())
    assert result["claims"] == 1
    assert result["claims_with_evidence"] == int(linked)
    assert result["claims_without_evidence"] == ([] if linked else [str(claim_id)])
    assert result["evidence_linked"] == 0
    assert result["orphan_evidence_links"] == 0
    assert result["orphan_evidence_sources"] == 0
    assert db.scalars.call_count == 1
    db.flush.assert_not_called()
    db.commit.assert_not_called()


def test_claim_audit_reports_orphan_evidence_and_sources():
    from app.services.knowledge_consistency_service import _content_citations

    claim_id, missing_claim, evidence_id, missing_evidence, missing_source = (
        uuid4() for _ in range(5)
    )
    db = Mock()
    db.scalars.side_effect = [
        Mock(**{"all.return_value": rows})
        for rows in ([claim_id, missing_claim], [evidence_id], [missing_source], [])
    ]
    db.execute.return_value.all.return_value = [
        (claim_id, evidence_id), (claim_id, missing_evidence),
    ]
    assert _content_citations(db, uuid4(), uuid4()) == {
        "claims": 2, "claims_with_evidence": 1,
        "claims_without_evidence": [str(missing_claim)],
        "evidence_linked": 2, "orphan_evidence_links": 1,
        "orphan_evidence_sources": 1, "consistent": False,
    }
    db.commit.assert_not_called()
    db.flush.assert_not_called()
