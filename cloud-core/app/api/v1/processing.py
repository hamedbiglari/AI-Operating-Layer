"""Processing progress and telemetry API (master prompt section 11).

    GET  /processing/telemetry                         current snapshot for the tenant
    GET  /processing/plans/{plan_id}/telemetry         snapshot scoped to one processing plan
    GET  /processing/plans/{plan_id}/events            SSE stream (replays persisted events, then live)
    GET  /processing/plans/{plan_id}/events/history    persisted events after a sequence (reconnect)
"""
from __future__ import annotations

import json
import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.security.dependencies import get_current_user
from app.services import processing_plan_service, processing_telemetry_service as telemetry

router = APIRouter(prefix="/processing", tags=["processing-telemetry"])
Reader = Depends(get_current_user)

TERMINAL_PLAN_STATES = ("completed", "cancelled", "failed")


def _plan_or_404(db: Session, plan_id: UUID, organization_id: UUID):
    plan = processing_plan_service.get_plan(db, organization_id=organization_id, plan_id=plan_id)
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Processing plan not found")
    return plan


@router.get("/telemetry")
def tenant_telemetry(user: User = Reader, db: Session = Depends(get_db)) -> dict:
    """Current section-11 progress snapshot for the caller's tenant."""
    return telemetry.compute_snapshot(db, organization_id=user.organization_id)


@router.get("/plans/{plan_id}/telemetry")
def plan_telemetry(plan_id: UUID, user: User = Reader, db: Session = Depends(get_db)) -> dict:
    plan = _plan_or_404(db, plan_id, user.organization_id)
    return telemetry.compute_snapshot(db, organization_id=user.organization_id, plan=plan)


@router.get("/plans/{plan_id}/events/history")
def plan_event_history(plan_id: UUID, after_sequence: int = Query(0, ge=0),
                       limit: int = Query(200, ge=1, le=1000),
                       user: User = Reader, db: Session = Depends(get_db)) -> dict:
    """Persisted progress events after ``after_sequence`` (reconnect recovery)."""
    plan = _plan_or_404(db, plan_id, user.organization_id)
    events = telemetry.list_events(db, organization_id=user.organization_id, plan_id=plan.id,
                                   after_sequence=after_sequence, limit=limit)
    return {
        "plan_id": str(plan.id),
        "events": [telemetry.serialize_event(e) for e in events],
        "latest_sequence": events[-1].sequence if events else after_sequence,
    }


def stream_session_factory():
    """One short-lived session per poll (overridable in tests, which run inside one transaction)."""
    from app.db.session import SessionLocal
    return SessionLocal()


@router.get("/plans/{plan_id}/events")
def plan_events(plan_id: UUID, after_sequence: int = Query(0, ge=0),
                user: User = Reader, db: Session = Depends(get_db)):
    """text/event-stream of processing progress: replays persisted events after
    ``after_sequence``, then live snapshots until the plan reaches a terminal state."""
    plan = _plan_or_404(db, plan_id, user.organization_id)
    organization_id = user.organization_id
    plan_id_value = plan.id

    def stream():
        cursor = after_sequence
        started = time.monotonic()
        last_payload = None
        while time.monotonic() - started < 600:
            session = stream_session_factory()
            try:
                plan_row = processing_plan_service.get_plan(
                    session, organization_id=organization_id, plan_id=plan_id_value)
                if plan_row is None:
                    yield 'event: error\ndata: {"detail": "processing plan no longer exists"}\n\n'
                    return
                events = telemetry.list_events(
                    session, organization_id=organization_id, plan_id=plan_id_value,
                    after_sequence=cursor, limit=200)
                for event in events:
                    cursor = event.sequence
                    data = json.dumps(event.payload, default=str, sort_keys=True)
                    yield f"id: {event.sequence}\nevent: progress\ndata: {data}\n\n"
                if not events:
                    snapshot = telemetry.compute_snapshot(
                        session, organization_id=organization_id, plan=plan_row)
                    payload = json.dumps(snapshot, default=str, sort_keys=True)
                    if payload != last_payload:
                        last_payload = payload
                        yield f"event: progress\ndata: {payload}\n\n"
                if plan_row.execution_status in TERMINAL_PLAN_STATES:
                    yield f"event: end\ndata: {json.dumps({'status': plan_row.execution_status})}\n\n"
                    return
            finally:
                session.close()
            time.sleep(1.0)
        yield 'event: end\ndata: {"status": "stream_timeout"}\n\n'

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})