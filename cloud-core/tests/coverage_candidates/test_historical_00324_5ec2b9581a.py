"""Regression tests for issue_challenge validation branches (ADR-138)."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, status
from sqlalchemy import func, select

from app.models.device_intelligence import DeviceChallenge
from app.services import device_intelligence_service as svc

D = "/api/v1/devices"


def _org_id(org) -> uuid.UUID:
    return uuid.UUID(str(org["organization"]["id"]))


def _user_for(org) -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), organization_id=_org_id(org))


def _challenge_count(db_session, org_id: uuid.UUID) -> int:
    return db_session.scalar(
        select(func.count()).select_from(DeviceChallenge).where(
            DeviceChallenge.organization_id == org_id
        )
    )


def test_issue_challenge_rejects_unknown_purpose_without_persisting(db_session, register_org):
    org = register_org()
    org_id = _org_id(org)
    before = _challenge_count(db_session, org_id)

    with pytest.raises(HTTPException) as exc_info:
        svc.issue_challenge(db_session, user=_user_for(org), purpose="revoke")

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == {
        "code": "malformed",
        "message": "purpose must be register or verify.",
    }
    assert _challenge_count(db_session, org_id) == before


def test_issue_challenge_verify_requires_credential_id_without_persisting(db_session, register_org):
    org = register_org()
    org_id = _org_id(org)
    before = _challenge_count(db_session, org_id)

    with pytest.raises(HTTPException) as exc_info:
        svc.issue_challenge(db_session, user=_user_for(org), purpose="verify", credential_id=None)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == {
        "code": "malformed",
        "message": "A verify challenge names the credential it is for.",
    }
    assert _challenge_count(db_session, org_id) == before


def test_register_challenge_endpoint_still_issues_a_challenge(client, register_org):
    org = register_org()
    response = client.post(f"{D}/challenges", headers=org["headers"], json={"purpose": "register"})
    assert response.status_code == status.HTTP_201_CREATED, response.text
    body = response.json()
    assert body["purpose"] == "register"
    assert body["credential_id"] is None
    assert body["algorithm"] == "ES256"
    assert body["challenge_id"]
    assert body["nonce"]
    assert body["signing_input"]
