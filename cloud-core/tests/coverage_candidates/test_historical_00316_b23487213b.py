"""Regression tests for citation_resolver.resolve edge guards."""
import uuid

from sqlalchemy import select

from app.models.publication import Publication, PublicationReference, SentenceSource
from app.models.source import Source

P = "/api/v1/publications"
K = "/api/v1/knowledge"


def _topic(client, org, name="Taranjabin"):
    response = client.post(
        K,
        headers=org["headers"],
        json={"canonical_name": name, "object_type": "plant"},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _source(client, org, title):
    response = client.post(
        "/api/v1/sources",
        headers=org["headers"],
        json={"title": title, "source_type": "scientific_paper"},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _publication(client, org, knowledge_object):
    response = client.post(
        P,
        headers=org["headers"],
        json={"knowledge_object_id": knowledge_object["id"]},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _sentence(client, org, publication, text_, kind="factual"):
    response = client.post(
        f"{P}/{publication['id']}/sentences",
        headers=org["headers"],
        json={"text": text_, "kind": kind},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_resolve_rejects_publication_already_published(client, register_org, db_session):
    org = register_org()
    knowledge_object = _topic(client, org)
    publication = _publication(client, org, knowledge_object)
    _sentence(client, org, publication, "A factual sentence.", kind="factual")

    publication_row = db_session.get(Publication, uuid.UUID(publication["id"]))
    publication_row.status = "published"
    db_session.commit()

    response = client.post(
        f"{P}/{publication['id']}/resolve",
        headers=org["headers"],
    )

    assert response.status_code == 409
    assert "already published" in response.text.lower()
    db_session.expire_all()
    assert db_session.get(Publication, uuid.UUID(publication["id"])).status == "published"


def test_resolve_skips_sentence_source_owned_by_another_organization(
    client, register_org, db_session
):
    org_a = register_org()
    org_b = register_org()
    knowledge_object = _topic(client, org_a)
    source_a = _source(client, org_a, "Organization A paper")
    source_b = _source(client, org_b, "Organization B paper")
    publication = _publication(client, org_a, knowledge_object)
    sentence = _sentence(
        client,
        org_a,
        publication,
        "A cross-organization source link must be ignored.",
        kind="factual",
    )

    source_a_row = db_session.get(Source, uuid.UUID(source_a["id"]))
    organization_a_id = source_a_row.organization_id
    sentence_id = uuid.UUID(sentence["id"])
    db_session.add(
        SentenceSource(
            id=uuid.uuid4(),
            organization_id=organization_a_id,
            publication_sentence_id=sentence_id,
            source_id=uuid.UUID(source_a["id"]),
            evidence_id=None,
            support="supports",
        )
    )
    db_session.add(
        SentenceSource(
            id=uuid.uuid4(),
            organization_id=organization_a_id,
            publication_sentence_id=sentence_id,
            source_id=uuid.UUID(source_b["id"]),
            evidence_id=None,
            support="supports",
        )
    )
    db_session.commit()

    response = client.post(
        f"{P}/{publication['id']}/resolve",
        headers=org_a["headers"],
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["references"] == 1
    assert result["sentences_without_evidence"] == []

    detail = client.get(f"{P}/{publication['id']}", headers=org_a["headers"])
    assert detail.status_code == 200, detail.text
    sentence_body = detail.json()["body"][0]["sentences"][0]
    assert sentence_body["citation_numbers"] == [1]
    assert sentence_body["evidence_unavailable"] is False

    db_session.expire_all()
    references = db_session.execute(
        select(PublicationReference).where(
            PublicationReference.publication_id == uuid.UUID(publication["id"])
        )
    ).scalars().all()
    assert len(references) == 1
    assert references[0].source_id == uuid.UUID(source_a["id"])
