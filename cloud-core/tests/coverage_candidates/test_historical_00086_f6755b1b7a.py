import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import JSON, Enum as SAEnum, true

from app.models.research_federation import ResearchQuestion
from app.models.research_planning import EvidenceCompletionTask
from app.services.research_planning_service import create_task


CT = "/api/v1/evidence-completion-tasks"


def _scalar_for(column):
    if isinstance(column.type, SAEnum) and column.type.enums:
        return column.type.enums[0]
    if isinstance(column.type, JSON):
        return {}
    try:
        py_type = column.type.python_type
    except NotImplementedError:
        return "test"
    if py_type is uuid.UUID:
        return uuid.uuid4()
    if py_type is bool:
        return False
    if py_type is int:
        return 0
    if py_type is float:
        return 0.0
    if py_type is Decimal:
        return Decimal("0")
    if py_type is datetime:
        return datetime.now(timezone.utc)
    if py_type is date:
        return date.today()
    if py_type is dict:
        return {}
    if py_type is list:
        return []
    if py_type is bytes:
        return b""
    return "test"


def _insert_row(db_session, model, **overrides):
    table = model.__table__
    column_names = {column.name for column in table.columns}
    clean = {key: value for key, value in overrides.items() if key in column_names}
    values = {}
    for column in table.columns:
        if column.name in clean:
            continue
        if column.primary_key:
            if column.default is None and column.server_default is None:
                values[column.name] = _scalar_for(column)
            continue
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        if column.foreign_keys:
            target = next(iter(column.foreign_keys)).column.table.name
            mapping = {
                "organizations": clean.get("organization_id"),
                "organization": clean.get("organization_id"),
                "users": clean.get("owner_user_id"),
                "user": clean.get("owner_user_id"),
                "knowledge_objects": clean.get("knowledge_object_id"),
                "knowledge_object": clean.get("knowledge_object_id"),
            }
            if target in mapping and mapping[target] is not None:
                values[column.name] = mapping[target]
                continue
        values[column.name] = _scalar_for(column)
    row = model(**values, **clean)
    db_session.add(row)
    db_session.flush()
    return row


def _knowledge_object(client, org):
    response = client.post(
        "/api/v1/knowledge",
        headers=org["headers"],
        json={"canonical_name": f"KO-{uuid.uuid4().hex[:8]}", "object_type": "ingredient"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _ids(org):
    return uuid.UUID(org["organization"]["id"]), uuid.UUID(org["user"]["id"])


def _task_kwargs(org, ko_id, **overrides):
    organization_id, actor_user_id = _ids(org)
    values = {
        "organization_id": organization_id,
        "knowledge_object_id": uuid.UUID(ko_id),
        "what_is_missing": "a direct human trial",
        "claim_id": None,
        "knowledge_gap_id": None,
        "research_question_id": None,
        "required_route": None,
        "required_directness": None,
        "actor_user_id": actor_user_id,
    }
    values.update(overrides)
    return values


def test_create_task_rejects_unknown_claim(client, register_org, db_session):
    org = register_org()
    ko = _knowledge_object(client, org)

    with pytest.raises(HTTPException) as exc_info:
        create_task(
            db_session,
            **_task_kwargs(org, ko["id"], claim_id=uuid.uuid4()),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Claim not found"


def test_create_task_rejects_unknown_knowledge_gap(client, register_org, db_session):
    org = register_org()
    ko = _knowledge_object(client, org)

    with pytest.raises(HTTPException) as exc_info:
        create_task(
            db_session,
            **_task_kwargs(org, ko["id"], knowledge_gap_id=uuid.uuid4()),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge gap not found"


def test_create_task_rejects_unknown_research_question(client, register_org, db_session):
    org = register_org()
    ko = _knowledge_object(client, org)

    with pytest.raises(HTTPException) as exc_info:
        create_task(
            db_session,
            **_task_kwargs(org, ko["id"], research_question_id=uuid.uuid4()),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Research question not found"


def test_create_task_accepts_shared_research_question(client, register_org, db_session):
    org = register_org()
    ko = _knowledge_object(client, org)
    organization_id, _actor_user_id = _ids(org)
    question = _insert_row(
        db_session,
        ResearchQuestion,
        organization_id=organization_id,
        knowledge_object_id=uuid.UUID(ko["id"]),
        privacy_state="shared",
        owner_user_id=None,
        question="What evidence is missing?",
        status="open",
    )

    task = create_task(
        db_session,
        **_task_kwargs(org, ko["id"], research_question_id=question.id),
    )

    assert task["status"] == "open"
    row = db_session.get(EvidenceCompletionTask, uuid.UUID(task["id"]))
    assert row is not None
    assert row.privacy_state == "shared"
    assert row.owner_user_id is None
    assert row.research_question_id == question.id


def test_create_task_rejects_private_reference_owned_by_another_user(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    other_org = register_org()
    ko = _knowledge_object(client, org)
    organization_id, actor_user_id = _ids(org)
    other_user_id = uuid.UUID(other_org["user"]["id"])

    from app.security import chat_ownership

    monkeypatch.setattr(
        chat_ownership,
        "readable_research_question_clause",
        lambda _actor_user_id: true(),
    )
    question = _insert_row(
        db_session,
        ResearchQuestion,
        organization_id=organization_id,
        knowledge_object_id=uuid.UUID(ko["id"]),
        privacy_state="private",
        owner_user_id=other_user_id,
        question="Private question owned elsewhere",
        status="open",
    )

    with pytest.raises(HTTPException) as exc_info:
        create_task(
            db_session,
            **_task_kwargs(
                org,
                ko["id"],
                research_question_id=question.id,
                actor_user_id=actor_user_id,
            ),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Research reference not found"


@pytest.mark.parametrize(
    "overrides, expected_detail",
    [
        (
            {"required_route": "not-a-real-route"},
            "required_route must be one of:",
        ),
        (
            {"required_directness": "sideways"},
            "required_directness must be direct or indirect",
        ),
    ],
)
def test_create_task_rejects_invalid_evidence_requirements(
    client, register_org, db_session, overrides, expected_detail
):
    org = register_org()
    ko = _knowledge_object(client, org)

    with pytest.raises(HTTPException) as exc_info:
        create_task(db_session, **_task_kwargs(org, ko["id"], **overrides))

    assert exc_info.value.status_code == 422
    assert expected_detail in exc_info.value.detail
