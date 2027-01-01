"""Processing progress and telemetry (master prompt section 11)."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest

from app.models.document import Document
from app.models.enums import DocumentExtractionStatus
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import processing_plan_service as plan_svc
from app.services import processing_telemetry_service as telemetry

BASE = "/api/v1/processing"


@pytest.fixture(autouse=True)
def stream_uses_test_session(db_session, monkeypatch):
    """The SSE stream opens its own session per poll; tests run inside one transaction."""
    import app.api.v1.processing as api

    class _Shared:
        def execute(self, *a, **k):
            db_session.expire_all()
            return db_session.execute(*a, **k)

        def __getattr__(self, name):
            return getattr(db_session, name)

        def close(self):
            pass

    monkeypatch.setattr(api, "stream_session_factory", lambda: _Shared())


def _ids(account):
    return uuid.UUID(account["organization"]["id"]), uuid.UUID(account["user"]["id"])


def _source(client, account, title="Paper"):
    r = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": title},
                    headers=account["headers"])
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _set_integrity(db_session, source_id, status, eligible):
    source = db_session.get(Source, source_id)
    source.publication_integrity_status = status
    source.scientific_evidence_eligible = eligible
    db_session.flush()
    return source


def _sse(client, url, headers):
    events = []
    with client.stream("GET", url, headers=headers) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        ev = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev = line[7:]
            elif line.startswith("data: "):
                events.append((ev, json.loads(line[6:])))
                if ev == "end":
                    break
    return events


def test_snapshot_reports_section_11_source_metrics(client, db_session, register_org):
    account = register_org()
    org_id, _ = _ids(account)
    eligible = _source(client, account, "Eligible")
    retracted = _source(client, account, "Retracted")
    _source(client, account, "Pending")
    _set_integrity(db_session, eligible, S.NOT_RETRACTED.value, True)
    _set_integrity(db_session, retracted, S.RETRACTED.value, False)

    snap = telemetry.compute_snapshot(db_session, organization_id=org_id)

    assert snap["total_registered_sources"] == 3
    assert snap["selected_sources"] == 3
    assert snap["prepared_sources"] == 1
    assert snap["excluded_sources"] == 1
    assert snap["sources_awaiting_processing"] == 1
    assert snap["retracted_publications"] == 1
    assert snap["publications_awaiting_integrity_verification"] == 1
    assert snap["sources_eligible_for_evidence"] == 1
    assert snap["sources_excluded_from_evidence"] == 2
    assert snap["percent_complete"] == round(100.0 * 2 / 3, 2)


def test_snapshot_tracks_document_progress_and_tenant_duplicates(client, db_session, register_org):
    account = register_org()
    other_account = register_org()
    org_id, _ = _ids(account)
    other_org_id, _ = _ids(other_account)
    ready = _source(client, account, "Extracted paper")
    pending = _source(client, account, "Paper being extracted")
    foreign = _source(client, other_account, "Foreign paper")
    _set_integrity(db_session, ready, S.NOT_RETRACTED.value, True)
    extracted = Document(
        organization_id=org_id, source_id=ready, title="Extracted",
        extraction_status=DocumentExtractionStatus.EXTRACTED, content_hash="a" * 64,
    )
    db_session.add_all([
        extracted,
        Document(organization_id=org_id, source_id=pending, title="In progress",
                 extraction_status=DocumentExtractionStatus.EXTRACTING),
        Document(organization_id=other_org_id, source_id=foreign, title="Foreign copy",
                 extraction_status=DocumentExtractionStatus.EXTRACTED, content_hash="a" * 64),
    ])
    db_session.flush()

    snapshot = telemetry.compute_snapshot(db_session, organization_id=org_id)

    assert snapshot["selected_sources"] == 2
    assert snapshot["sources_processing"] == 1
    assert snapshot["sources_succeeded"] == 1
    assert snapshot["previously_processed_sources"] == 1
    assert snapshot["duplicate_sources"] == 0

    db_session.add(Document(
        organization_id=org_id, source_id=pending, title="Local copy",
        extraction_status=DocumentExtractionStatus.EXTRACTED, content_hash=extracted.content_hash,
    ))
    db_session.flush()

    snapshot = telemetry.compute_snapshot(db_session, organization_id=org_id)

    assert snapshot["sources_processing"] == 1
    assert snapshot["sources_succeeded"] == 2
    assert snapshot["duplicate_sources"] == 2


def test_eta_is_unknown_without_measured_rate(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)

    snap = telemetry.compute_snapshot(db_session, organization_id=org_id, plan=plan,
                                      now=plan.created_at + timedelta(seconds=10))

    assert snap["eta_seconds"] is None
    assert snap["eta_known"] is False
    assert snap["eta_display"] == "unknown"
    assert snap["estimated_completion_time"] is None
    assert snap["processing_speed"] is None


def test_eta_is_computed_from_measured_rate(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    first = plan_svc.add_task(db_session, plan=plan, task_key="t1", stage="extract")
    plan_svc.add_task(db_session, plan=plan, task_key="t2", stage="normalize")
    plan_svc.add_task(db_session, plan=plan, task_key="t3", stage="chunk")
    plan_svc.add_task(db_session, plan=plan, task_key="t4", stage="embed")
    plan_svc.start_task(db_session, first)
    plan_svc.complete_task(db_session, first, checkpoint_ref="cp-1")

    snap = telemetry.compute_snapshot(db_session, organization_id=org_id, plan=plan,
                                      now=plan.created_at + timedelta(seconds=10))

    assert snap["total_tasks"] == 4
    assert snap["completed_tasks"] == 1
    assert snap["percent_complete"] == 25.0
    assert snap["processing_speed"] == round(1 / 10, 6)
    assert snap["eta_seconds"] == round(3 / (1 / 10), 3)
    assert snap["eta_known"] is True
    assert snap["estimated_completion_time"] is not None
    assert snap["last_successful_checkpoint"] == "cp-1"


def test_snapshot_reports_task_metrics_and_retry_activity(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    first = plan_svc.add_task(db_session, plan=plan, task_key="t1", stage="extract")
    plan_svc.add_task(db_session, plan=plan, task_key="t2", stage="normalize", depends_on=["t1"])
    plan_svc.add_task(db_session, plan=plan, task_key="t3", stage="chunk", depends_on=["t2"])
    plan_svc.start_task(db_session, first)
    plan_svc.fail_task(db_session, first, error="boom")

    snap = telemetry.compute_snapshot(db_session, organization_id=org_id, plan=plan)

    assert snap["pending_tasks"] == 3
    assert snap["current_stage"] == "extract"
    assert snap["retry_activity"]["retrying_tasks"] == 1
    assert snap["retry_activity"]["total_attempts"] == 1


def test_snapshot_events_persist_and_replay_after_sequence(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = plan_svc.add_task(db_session, plan=plan, task_key="t1", stage="extract")

    first, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)
    assert first is not None
    duplicate, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)
    assert duplicate is None

    plan_svc.start_task(db_session, task)
    plan_svc.complete_task(db_session, task, checkpoint_ref="cp-1")
    second, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)
    assert second is not None and second.sequence > first.sequence

    replayed = telemetry.list_events(db_session, organization_id=org_id, plan_id=plan.id,
                                     after_sequence=first.sequence)
    assert [e.sequence for e in replayed] == [second.sequence]
    assert replayed[0].payload["completed_tasks"] == 1
    assert replayed[0].payload["last_successful_checkpoint"] == "cp-1"


def test_telemetry_api_is_tenant_scoped(client, db_session, register_org):
    account = register_org()
    other = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)

    snap = client.get(f"{BASE}/telemetry", headers=account["headers"])
    assert snap.status_code == 200 and "total_registered_sources" in snap.json()
    scoped = client.get(f"{BASE}/plans/{plan.id}/telemetry", headers=account["headers"])
    assert scoped.status_code == 200 and scoped.json()["plan_id"] == str(plan.id)

    assert client.get(f"{BASE}/telemetry").status_code == 401
    assert client.get(f"{BASE}/plans/{plan.id}/telemetry", headers=other["headers"]).status_code == 404
    assert client.get(f"{BASE}/plans/{plan.id}/events/history", headers=other["headers"]).status_code == 404


def test_event_history_endpoint_replays_persisted_events(client, db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)

    r = client.get(f"{BASE}/plans/{plan.id}/events/history", headers=account["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["events"]) == 1
    assert body["latest_sequence"] == body["events"][0]["sequence"]
    empty = client.get(f"{BASE}/plans/{plan.id}/events/history?after_sequence={body['latest_sequence']}",
                       headers=account["headers"])
    assert empty.json()["events"] == []


def test_sse_streams_progress_and_ends_for_terminal_plan(client, db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = plan_svc.add_task(db_session, plan=plan, task_key="t1", stage="extract")
    plan_svc.start_task(db_session, task)
    plan_svc.complete_task(db_session, task, checkpoint_ref="cp-1")
    plan_svc.refresh_plan_status(db_session, plan)
    assert plan.execution_status == "completed"
    telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)

    events = _sse(client, f"{BASE}/plans/{plan.id}/events", account["headers"])
    kinds = [e for e, _ in events]
    assert kinds[0] == "progress" and kinds[-1] == "end"
    assert events[-1][1]["status"] == "completed"
    assert events[0][1]["completed_tasks"] == 1


def test_format_terminal_reports_stage_and_unknown_eta():
    line = telemetry.format_terminal({
        "percent_complete": 50.0, "prepared_sources": 1, "selected_sources": 2,
        "sources_processing": 1, "sources_failed": 0, "completed_tasks": 1, "total_tasks": 2,
        "current_stage": "extract", "elapsed_seconds": 5.0, "eta_seconds": None,
        "processing_speed": None, "current_provider": "openai", "current_model": "gpt-x",
        "retry_activity": {"retrying_tasks": 0}, "last_successful_checkpoint": "cp-1",
    })
    assert "50.00%" in line and "stage=extract" in line and "ETA=unknown" in line
    assert "openai/gpt-x" in line and "checkpoint=cp-1" in line

def test_snapshot_counts_archived_selected_sources_only_in_the_plan_tenant(
    client, db_session, register_org,
):
    account = register_org()
    other = register_org()
    org_id, user_id = _ids(account)
    active_id = _source(client, account, title="Active in tenant")
    archived_id = _source(client, account, title="Archived in tenant")
    foreign_id = _source(client, other, title="Foreign source")
    archived = db_session.get(Source, archived_id)
    archived.archived_at = telemetry._now()
    db_session.flush()
    plan = plan_svc.create_plan(
        db_session, organization_id=org_id, actor_user_id=user_id,
        selected_source_ids=[str(active_id), str(archived_id), str(foreign_id)],
    )

    snapshot = telemetry.compute_snapshot(db_session, organization_id=org_id, plan=plan)

    assert snapshot["organization_id"] == str(org_id)
    assert snapshot["plan_id"] == str(plan.id)
    assert snapshot["total_registered_sources"] == 1
    assert snapshot["selected_sources"] == 2
    assert snapshot["sources_excluded_from_evidence"] == 2


def test_running_stage_takes_priority_and_preserves_plan_checkpoint(db_session, register_org):
    org_id, user_id = _ids(register_org())
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    plan.checkpoint_refs = ["earlier", "resumable"]
    plan_svc.add_task(db_session, plan=plan, task_key="pending", stage="extract")
    running = plan_svc.add_task(db_session, plan=plan, task_key="independent", stage="normalize")
    plan_svc.start_task(db_session, running)

    snapshot = telemetry.compute_snapshot(db_session, organization_id=org_id, plan=plan)

    assert snapshot["running_tasks"] == 1
    assert snapshot["pending_tasks"] == 1
    assert snapshot["current_stage"] == "normalize"
    assert snapshot["last_successful_checkpoint"] == "resumable"
    assert snapshot["completed_tasks"] == 0


def test_slow_plan_preserves_eta_after_display_rate_rounds_to_zero(db_session, register_org):
    org_id, user_id = _ids(register_org())
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    first = plan_svc.add_task(db_session, plan=plan, task_key="t1", stage="extract")
    plan_svc.add_task(db_session, plan=plan, task_key="t2", stage="normalize")
    plan_svc.start_task(db_session, first)
    plan_svc.complete_task(db_session, first)
    elapsed = timedelta(days=30)
    snap = telemetry.compute_snapshot(db_session, organization_id=org_id, plan=plan,
                                      now=plan.created_at + elapsed)
    assert snap["percent_complete"] == 50.0
    assert snap["eta_known"] is True
    assert snap["eta_seconds"] == elapsed.total_seconds()


def test_reconnect_after_last_event_returns_final_snapshot_and_end(client, db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = plan_svc.add_task(db_session, plan=plan, task_key="t1", stage="extract")
    event, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)
    plan_svc.cancel_plan(db_session, plan)
    plan_svc.refresh_plan_status(db_session, plan)
    assert task.status == plan.execution_status == "cancelled"
    events = _sse(client, f"{BASE}/plans/{plan.id}/events?after_sequence={event.sequence}", account["headers"])
    assert [name for name, _ in events] == ["progress", "end"]
    assert events[0][1]["plan_status"] == "cancelled"
    assert events[0][1]["pending_tasks"] == 0
    assert events[1][1] == {"status": "cancelled"}


def test_organization_snapshot_deduplication_is_independent_of_plan_events(db_session, register_org):
    org_id, user_id = _ids(register_org())
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    first, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id)
    scoped, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id, plan=plan)
    repeat, _ = telemetry.record_snapshot_if_changed(db_session, organization_id=org_id)
    assert first.plan_id is None
    assert scoped.plan_id == plan.id and scoped.sequence > first.sequence
    assert repeat is None


def test_task_lease_recovery_and_plan_serialization(db_session, register_org):
    org_id, user_id = _ids(register_org())
    plan = plan_svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = plan_svc.add_task(db_session, plan=plan, task_key="extract", stage="extract", max_attempts=2)
    with pytest.raises(ValueError, match="not running"):
        plan_svc.heartbeat_task(db_session, task)
    with pytest.raises(ValueError, match="not awaiting review"):
        plan_svc.resolve_review(db_session, task, approve=True)
    with pytest.raises(ValueError, match="Only a running plan"):
        plan_svc.pause_plan(db_session, plan)
    with pytest.raises(ValueError, match="Only a paused plan"):
        plan_svc.resume_plan(db_session, plan)
    assert "tasks" not in plan_svc.serialize_plan(plan)
    plan_svc.start_task(db_session, task, lease_owner="worker-a", lease_seconds=90)
    with pytest.raises(ValueError, match="not pending"):
        plan_svc.start_task(db_session, task)
    expiry = task.lease_expires_at
    active = plan_svc.recover_plan(db_session, plan, now=expiry - timedelta(microseconds=1))
    assert active == {"reclaimed": [], "failed": []}
    serialized = plan_svc.serialize_plan(plan, [task])["tasks"][0]
    assert serialized["lease_owner"] == "worker-a"
    assert serialized["lease_expires_at"] == expiry.isoformat()
    assert serialized["finished_at"] is None
    recovered = plan_svc.recover_plan(db_session, plan, now=expiry)
    assert recovered == {"reclaimed": ["extract"], "failed": []}
    assert task.lease_owner is None and task.attempts == 1
    plan_svc.start_task(db_session, task, lease_owner="worker-b")
    exhausted = plan_svc.recover_plan(db_session, plan, now=task.lease_expires_at)
    assert exhausted == {"reclaimed": [], "failed": ["extract"]}
    plan_svc.refresh_plan_status(db_session, plan)
    assert plan.execution_status == "failed"
    assert plan_svc.ready_tasks(db_session, plan) == []
