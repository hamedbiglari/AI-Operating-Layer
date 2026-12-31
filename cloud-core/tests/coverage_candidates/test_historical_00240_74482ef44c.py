"""Unit regressions for the synthesis API's broker handoff."""

import logging
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from app.api.v1 import synthesis
from app.models.synthesis import SynthesisRun
from app.workers import tasks


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Override the Redis-backed suite fixture for these broker-free unit tests."""


@pytest.fixture
def queued_run():
    return SynthesisRun(
        id=UUID("b525c9ca-beba-44cb-ae0c-240137679f9e"),
        status="queued",
        failure_reason=None,
    )


@pytest.fixture
def task_delay(monkeypatch):
    delay = Mock(name="advance_synthesis_run.delay")
    monkeypatch.setattr(tasks, "advance_synthesis_run", SimpleNamespace(delay=delay))
    return delay


def test_dispatch_enqueues_the_run_uuid_as_a_string(queued_run, task_delay, caplog):
    with caplog.at_level(logging.WARNING, logger=synthesis.__name__):
        synthesis.dispatch(queued_run)

    task_delay.assert_called_once_with(str(queued_run.id))
    assert queued_run.status == "queued"
    assert not [record for record in caplog.records if record.name == synthesis.__name__]


def test_dispatch_warns_and_leaves_run_queued_when_broker_is_down(
    queued_run, task_delay, caplog
):
    error = ConnectionError("test broker unavailable")
    task_delay.side_effect = error

    with caplog.at_level(logging.WARNING, logger=synthesis.__name__):
        synthesis.dispatch(queued_run)

    task_delay.assert_called_once_with(str(queued_run.id))
    assert queued_run.status == "queued"
    assert queued_run.failure_reason is None
    assert [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == synthesis.__name__
    ] == [
        (logging.WARNING, f"synthesis dispatch failed for {queued_run.id}: {error}")
    ]
