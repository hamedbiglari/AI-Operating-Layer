"""Regression tests for owner account backup failure cleanup."""
from __future__ import annotations

import tempfile
import uuid

import pytest

import app.api.v1.support as support
import app.services.account_backup_service as backup_service
from app.models.user import User


def test_download_my_backup_closes_spool_and_preserves_exception(
    db_session, register_org, monkeypatch,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    assert user is not None

    created_spools = []

    def spooled_factory(max_size, mode):
        spool = tempfile.SpooledTemporaryFile(max_size=max_size, mode=mode)
        created_spools.append(spool)
        return spool

    failure = RuntimeError("backup generation failed")

    def failing_backup(db, target_user, spool):
        assert db is db_session
        assert target_user.id == user.id
        assert spool is created_spools[0]
        raise failure

    monkeypatch.setattr(support, "SpooledTemporaryFile", spooled_factory)
    monkeypatch.setattr(backup_service, "build_account_backup", failing_backup)

    with pytest.raises(RuntimeError) as raised:
        support.download_my_backup(user=user, db=db_session)

    assert raised.value is failure
    assert len(created_spools) == 1
    assert created_spools[0].closed is True
