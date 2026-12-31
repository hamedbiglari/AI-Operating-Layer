"""Regression coverage for AI working-memory kind validation."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.models.ai_center import AIWorkingMemory
from app.services import ai_memory_service as memory


@pytest.fixture()
def organization_id(register_org):
    org = register_org()
    return uuid.UUID(str(org["organization"]["id"]))


@pytest.mark.parametrize(
    "kind",
    ["", "not_a_kind", "JOB_STATE", "intermediate_finding "],
)
def test_write_rejects_unknown_memory_kind_without_persisting(
    db_session, organization_id, kind
):
    before = db_session.execute(
        select(func.count())
        .select_from(AIWorkingMemory)
        .where(AIWorkingMemory.organization_id == organization_id)
    ).scalar_one()

    with pytest.raises(ValueError) as exc_info:
        memory.write(
            db_session,
            organization_id=organization_id,
            job_key="job-invalid-kind",
            kind=kind,
            content={"finding": "must not be stored"},
            created_by="tester",
            commit=True,
        )

    assert str(exc_info.value) == f"unknown memory kind {kind}"

    after = db_session.execute(
        select(func.count())
        .select_from(AIWorkingMemory)
        .where(AIWorkingMemory.organization_id == organization_id)
    ).scalar_one()
    assert after == before
