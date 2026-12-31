from datetime import datetime, timedelta, timezone
from uuid import UUID
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.knowledge_web_search import KnowledgeRefreshSchedule, KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.services.knowledge_refresh_schedule_service import next_occurrence, process_due_schedules
from app.services.knowledge_web_search_service import url_hash

UTC = timezone.utc


@pytest.mark.parametrize("frequency,kwargs,expected", [
    ("daily", {}, datetime(2026, 12, 16, 3, tzinfo=UTC)),
    ("weekly", {"weekday": 0}, datetime(2026, 12, 21, 3, tzinfo=UTC)),
    ("monthly", {"day_of_month": 28}, datetime(2026, 12, 28, 3, tzinfo=UTC)),
    ("quarterly", {"day_of_month": 1}, datetime(2027, 1, 1, 3, tzinfo=UTC)),
    ("semiannual", {"day_of_month": 1}, datetime(2027, 1, 1, 3, tzinfo=UTC)),
    ("annual", {"day_of_month": 1, "month_of_year": 1}, datetime(2027, 1, 1, 3, tzinfo=UTC)),
    ("custom", {"interval_days": 7}, datetime(2026, 12, 23, 3, tzinfo=UTC)),
])
def test_next_schedule_occurrence_respects_frequency(frequency, kwargs, expected):
    now = datetime(2026, 12, 16, 2, tzinfo=UTC)
    assert next_occurrence(frequency=frequency, timezone_name="UTC", local_time="03:00",
                           now=now, **kwargs) == expected


def test_timezone_dst_gap_moves_to_first_valid_local_minute():
    now = datetime(2026, 3, 7, 12, tzinfo=UTC)
    result = next_occurrence(frequency="weekly", timezone_name="America/New_York",
                             local_time="02:30", weekday=6, now=now)
    assert result == datetime(2026, 3, 8, 7, tzinfo=UTC)  # 03:00 after the skipped hour


def test_timezone_dst_fold_uses_first_occurrence():
    now = datetime(2026, 10, 31, 12, tzinfo=UTC)
    result = next_occurrence(frequency="weekly", timezone_name="America/New_York",
                             local_time="01:30", weekday=6, now=now)
    assert result == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)


def test_manual_schedule_has_no_automatic_run():
    assert next_occurrence(frequency="manual", timezone_name="UTC", local_time="03:00",
                           now=datetime(2026, 12, 16, tzinfo=UTC)) is None
    with pytest.raises(ValueError):
        next_occurrence(frequency="daily", timezone_name="Invalid/Zone", local_time="03:00",
                        now=datetime(2026, 12, 16, tzinfo=UTC))


def _knowledge(client, account, name="schedule target"):
    response = client.post("/api/v1/knowledge", headers=account["headers"],
                           json={"canonical_name": name, "object_type": "topic"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _schedule_body(**overrides):
    return {
        "frequency": "daily", "timezone": "Asia/Tehran", "local_time": "03:00",
        "weekday": 1, "day_of_month": 15, "month_of_year": 1, "interval_days": 7,
        "run_mode": "recheck_urls", "depth": 100, "country": "ALL", "search_lang": "fa",
        "status": "active", "auto_process_authorized": False,
        "authorization_expires_at": None, "max_sources_per_run": 100,
        "max_provider_requests_per_run": 100,
        **overrides,
    }


def test_schedule_api_is_owner_scoped_and_pause_resume_cancel(client, register_org):
    owner, other = register_org(), register_org()
    knowledge_id = _knowledge(client, owner)
    path = f"/api/v1/knowledge-web-search/schedules/{knowledge_id}"
    missing = client.post(path + "/pause", headers=owner["headers"])
    assert missing.status_code == 404 and missing.json()["error"]["message"] == "Refresh schedule not found"
    expiry = datetime.now(UTC) + timedelta(days=30)
    created = client.put(path, headers=owner["headers"],
                         json=_schedule_body(auto_process_authorized=True,
                                             authorization_expires_at=expiry.isoformat(),
                                             max_sources_per_run=7,
                                             max_provider_requests_per_run=11))
    assert created.status_code == 200, created.text
    assert created.json()["auto_process_authorized"] is True
    assert created.json()["max_sources_per_run"] == 7
    assert created.json()["max_provider_requests_per_run"] == 11
    assert created.json()["authorization_expires_at"]
    assert created.json()["next_run_at"]
    assert client.get(path, headers=owner["headers"]).json()["frequency"] == "daily"
    assert client.get(path, headers=other["headers"]).status_code == 404
    assert client.put(path, headers=other["headers"], json=_schedule_body()).status_code == 404

    paused = client.post(path + "/pause", headers=owner["headers"]).json()
    assert paused["status"] == "paused" and paused["next_run_at"] is None
    resumed = client.post(path + "/resume", headers=owner["headers"]).json()
    assert resumed["status"] == "active" and resumed["next_run_at"]
    cancelled = client.post(path + "/cancel", headers=owner["headers"]).json()
    assert cancelled["status"] == "cancelled" and cancelled["next_run_at"] is None


def test_schedule_api_rejects_unknown_timezone(client, register_org):
    account = register_org()
    knowledge_id = _knowledge(client, account)
    response = client.put(f"/api/v1/knowledge-web-search/schedules/{knowledge_id}",
                          headers=account["headers"], json=_schedule_body(timezone="Mars/Olympus"))
    assert response.status_code == 422


def test_schedule_api_requires_future_expiring_auto_processing_consent(client, register_org):
    account = register_org()
    knowledge_id = _knowledge(client, account)
    path = f"/api/v1/knowledge-web-search/schedules/{knowledge_id}"
    missing = client.put(path, headers=account["headers"],
                         json=_schedule_body(auto_process_authorized=True))
    assert missing.status_code == 422
    expired = client.put(path, headers=account["headers"],
                         json=_schedule_body(auto_process_authorized=True,
                                             authorization_expires_at=(datetime.now(UTC) - timedelta(seconds=1)).isoformat()))
    assert expired.status_code == 422


def test_schedule_annual_date_uses_selected_month_and_custom_interval_starts_at_next_time():
    now = datetime(2026, 12, 16, 2, tzinfo=UTC)
    assert next_occurrence(frequency="annual", timezone_name="UTC", local_time="03:00", now=now,
                           month_of_year=5, day_of_month=10) == datetime(2027, 5, 10, 3, tzinfo=UTC)
    assert next_occurrence(frequency="custom", timezone_name="UTC", local_time="03:00", now=now,
                           interval_days=7) == datetime(2026, 12, 23, 3, tzinfo=UTC)


def test_due_schedule_creates_one_owner_scoped_refresh_run(client, register_org, db_session):
    account = register_org()
    knowledge_id = UUID(_knowledge(client, account))
    org_id, user_id = UUID(account["organization"]["id"]), UUID(account["user"]["id"])
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    schedule = KnowledgeRefreshSchedule(
        organization_id=org_id, owner_user_id=user_id, knowledge_object_id=knowledge_id,
        frequency="daily", timezone_name="UTC", local_time="03:00", run_mode="recheck_urls",
        requested_depth=20, country="US", search_lang="en", status="active",
        next_run_at=datetime(2026, 12, 16, 11, 59, tzinfo=UTC),
    )
    db_session.add(schedule)
    db_session.commit()

    first = process_due_schedules(db_session, now=now)
    assert first["scheduled_count"] == 1 and first["error_count"] == 0
    db_session.refresh(schedule)
    assert schedule.last_run_at == now and schedule.last_run_ids == first["refresh_run_ids"]
    assert schedule.next_run_at > now
    run = db_session.execute(select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.id == UUID(first["refresh_run_ids"][0]),
        KnowledgeWebSearchRun.organization_id == org_id,
        KnowledgeWebSearchRun.owner_user_id == user_id,
        KnowledgeWebSearchRun.knowledge_object_id == knowledge_id,
    )).scalar_one()
    assert run.refresh_options["schedule_id"] == str(schedule.id)
    second = process_due_schedules(db_session, now=now)
    assert second["scheduled_count"] == 0


def test_due_auto_recheck_applies_source_count_budget_to_ranked_selection(
    client, register_org, db_session, monkeypatch,
):
    account = register_org()
    knowledge_id = UUID(_knowledge(client, account))
    org_id, user_id = UUID(account["organization"]["id"]), UUID(account["user"]["id"])
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    schedule = KnowledgeRefreshSchedule(
        organization_id=org_id, owner_user_id=user_id, knowledge_object_id=knowledge_id,
        frequency="daily", timezone_name="UTC", local_time="03:00", run_mode="recheck_urls",
        requested_depth=20, country="US", search_lang="en", status="active",
        auto_process_authorized=True, authorization_expires_at=now + timedelta(days=1),
        max_sources_per_run=3, next_run_at=now - timedelta(minutes=1),
        max_provider_requests_per_run=5,
    )
    db_session.add(schedule)
    db_session.commit()
    from app.services import knowledge_web_search_service as web
    original_refresh = web.refresh_run

    def refresh_with_fixture_urls(db, *args, **kwargs):
        run = original_refresh(db, *args, **kwargs)
        for position in range(1, 9):
            url = f"https://fixture{position}.example/article"
            db.add(KnowledgeWebSearchResult(
                organization_id=org_id, run_id=run.id, url=url, normalized_url=url,
                url_hash=url_hash(url), position=position, title=f"Fixture {position}",
                matched_queries=[], comparison_state="already_saved", selected=True,
            ))
        run.result_count = run.already_saved_count = 8
        db.flush()
        return run

    monkeypatch.setattr(web, "refresh_run", refresh_with_fixture_urls)
    result = process_due_schedules(db_session, now=now)
    assert result["scheduled_count"] == 1
    run = db_session.get(KnowledgeWebSearchRun, UUID(result["refresh_run_ids"][0]))
    assert run.refresh_options["max_sources_per_run"] == 3
    assert run.refresh_options["max_provider_requests_per_run"] == 5
    selected = db_session.scalar(select(KnowledgeWebSearchResult.id).where(
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
    ).order_by(KnowledgeWebSearchResult.position).limit(1))
    assert selected is not None
    assert db_session.query(KnowledgeWebSearchResult).filter(
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
    ).count() == 3
    assert db_session.scalar(select(KnowledgeWebSearchResult.position).where(
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
    ).order_by(KnowledgeWebSearchResult.position.desc()).limit(1)) == 3


def test_expired_automatic_authorization_pauses_before_scheduling_a_run(client, register_org, db_session):
    account = register_org()
    knowledge_id = UUID(_knowledge(client, account))
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    schedule = KnowledgeRefreshSchedule(
        organization_id=UUID(account["organization"]["id"]),
        owner_user_id=UUID(account["user"]["id"]), knowledge_object_id=knowledge_id,
        frequency="daily", timezone_name="UTC", local_time="03:00", run_mode="recheck_urls",
        requested_depth=20, country="US", search_lang="en", status="active",
        auto_process_authorized=True, authorization_expires_at=now - timedelta(seconds=1),
        max_sources_per_run=10, next_run_at=now - timedelta(minutes=1),
    )
    db_session.add(schedule)
    db_session.commit()
    result = process_due_schedules(db_session, now=now)
    db_session.refresh(schedule)
    assert result["scheduled_count"] == 0 and result["error_count"] == 1
    assert schedule.status == "paused" and schedule.next_run_at is None
    assert "authorization expired" in schedule.last_error.lower()


def test_already_queued_source_job_stops_after_schedule_authorization_expires(
    client, register_org, db_session,
):
    account = register_org()
    knowledge_id = UUID(_knowledge(client, account))
    now = datetime.now(UTC)
    schedule = KnowledgeRefreshSchedule(
        organization_id=UUID(account["organization"]["id"]),
        owner_user_id=UUID(account["user"]["id"]), knowledge_object_id=knowledge_id,
        frequency="daily", timezone_name="UTC", local_time="03:00", run_mode="recheck_urls",
        requested_depth=20, country="US", search_lang="en", status="paused",
        auto_process_authorized=True, authorization_expires_at=now - timedelta(seconds=1),
        max_sources_per_run=10,
    )
    source = client.post("/api/v1/sources", headers=account["headers"],
                         json={"source_type": "scientific_paper", "title": "Scheduled test"})
    assert source.status_code == 201, source.text
    from app.models.enums import SyncJobStatus
    from app.services import ingestion_job_service, url_ingestion_service
    job, created = url_ingestion_service.create_url_ingestion_job(
        db_session, organization_id=schedule.organization_id, source_id=UUID(source.json()["id"]),
        owner_user_id=schedule.owner_user_id, url="https://example.org/scheduled", title="Scheduled test",
        language="en",
    )
    assert created
    db_session.add(schedule)
    db_session.flush()
    job.payload = {**job.payload, "refresh_schedule_id": str(schedule.id),
                   "refresh_authorization_expires_at": schedule.authorization_expires_at.isoformat()}
    db_session.commit()
    result = ingestion_job_service.run_ingestion_job(db_session, job_id=job.id)
    db_session.refresh(job)
    assert result["status"] == "error" and result["retryable"] is False
    assert job.status == SyncJobStatus.FAILED
    assert "authorization" in job.error_message.lower()
