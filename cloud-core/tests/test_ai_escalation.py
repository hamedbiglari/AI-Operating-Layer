"""Section 16: adaptive model escalation engine."""
import uuid

import pytest
from sqlalchemy import select

from app.models.ai_center import AIEscalationEvent, AIJob
from app.services import ai_job_service
from tests.test_ai_center import B, Scripted, acct, cred_key, mk_account, mk_policy, mk_provider, ok_body  # noqa: F401

E = "/api/v1/ai-center"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


@pytest.fixture(autouse=True)
def no_background(monkeypatch):
    import app.api.v1.ai_center as api
    monkeypatch.setattr(api, "_run_in_background", lambda job_id: None)


def _model(client, h, provider_id, name, **kw):
    body = {"provider_id": provider_id, "name": name, "approval_status": "approved",
            "availability": "available", **kw}
    r = client.post(f"{E}/models", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _esc_policy(client, h, rules, **kw):
    body = {"name": f"esc-{uuid.uuid4().hex[:6]}", "rules": rules, **kw}
    r = client.post(f"{E}/escalation-policies", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_escalation_policy_crud(client, org):
    h = org["headers"]
    p = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "strong"}], max_escalations=2)
    assert p["max_escalations"] == 2 and p["allow_paid_escalation"] is False
    assert p["rules"][0]["model"] == "strong"
    got = client.get(f"{E}/escalation-policies", headers=h).json()
    assert got["total"] == 1
    patched = client.patch(f"{E}/escalation-policies/{p['id']}", headers=h,
                           json={"allow_paid_escalation": True, "max_escalations": 5})
    assert patched.status_code == 200 and patched.json()["max_escalations"] == 5
    assert client.delete(f"{E}/escalation-policies/{p['id']}", headers=h).status_code == 204
    assert client.get(f"{E}/escalation-policies", headers=h).json()["total"] == 0


def test_delete_referenced_escalation_policy_is_refused(client, org):
    h = org["headers"]
    prov = mk_provider(client, h)
    acc = mk_account(client, h, prov["id"], "A")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "strong"}])
    pol = mk_policy(client, h, "manual_single", [{"account_id": acc["id"], "model": "m"}],
                    escalation_policy_id=esc["id"])
    assert pol["escalation_policy_id"] == esc["id"]
    assert client.delete(f"{E}/escalation-policies/{esc['id']}", headers=h).status_code == 409
    cleared = client.patch(f"{E}/routing-policies/{pol['id']}", headers=h, json={"clear_escalation_policy": True})
    assert cleared.json()["escalation_policy_id"] is None
    assert client.delete(f"{E}/escalation-policies/{esc['id']}", headers=h).status_code == 204


def test_dry_run_explains_without_recording(client, org):
    h = org["headers"]
    prov = mk_provider(client, h)
    mk_account(client, h, prov["id"], "A")
    _model(client, h, prov["id"], "strong", capabilities=["scientific_research"], supports_reasoning=True,
           input_price_per_million="0", price_verified_at="2026-12-01T00:00:00Z", price_currency="USD")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "strong",
                                   "reason": "output failed validation"}])
    r = client.post(f"{E}/escalation/evaluate", headers=h,
                    json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak",
                          "job_key": "job-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["should_escalate"] is True
    assert body["selected_model"] == "strong"
    assert body["previous_model"] == "weak"
    assert "weak" in body["explanation"] and "strong" in body["explanation"]
    assert body["escalation_index"] == 1
    assert client.get(f"{E}/escalation/events?job_key=job-1", headers=h).json() == []

    applied = client.post(f"{E}/escalation/evaluate", headers=h,
                          json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak",
                                "job_key": "job-1", "apply": True})
    assert applied.json()["event_id"]
    events = client.get(f"{E}/escalation/events?job_key=job-1", headers=h).json()
    assert len(events) == 1 and events[0]["selected_model"] == "strong" and events[0]["previous_model"] == "weak"


def test_rule_not_in_verified_registry_is_skipped(client, org):
    h = org["headers"]
    prov = mk_provider(client, h)
    mk_account(client, h, prov["id"], "A")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "retired-model-2019"}])
    r = client.post(f"{E}/escalation/evaluate", headers=h,
                    json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak"})
    body = r.json()
    assert body["should_escalate"] is False
    assert "verified model registry" in body["reason"]
    assert body["skipped"] and "not in the verified model registry" in body["skipped"][0]["reason"]


def test_paid_escalation_requires_authorization(client, org):
    h = org["headers"]
    prov = mk_provider(client, h)
    mk_account(client, h, prov["id"], "A")
    _model(client, h, prov["id"], "paid-strong", input_price_per_million="5.00",
           price_verified_at="2026-12-01T00:00:00Z", price_currency="USD")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "paid-strong"}])
    r = client.post(f"{E}/escalation/evaluate", headers=h,
                    json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak"})
    body = r.json()
    assert body["should_escalate"] is False
    assert "paid escalation is not authorized" in body["skipped"][0]["reason"]

    client.patch(f"{E}/escalation-policies/{esc['id']}", headers=h, json={"allow_paid_escalation": True})
    r2 = client.post(f"{E}/escalation/evaluate", headers=h,
                     json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak"})
    assert r2.json()["should_escalate"] is True and r2.json()["paid_state"] == "paid"


def test_escalation_limit_and_attempted_model_prevent_loops(client, org):
    h = org["headers"]
    prov = mk_provider(client, h)
    mk_account(client, h, prov["id"], "A")
    _model(client, h, prov["id"], "strong", input_price_per_million="0", price_verified_at="2026-12-01T00:00:00Z")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "strong"}], max_escalations=1)
    first = client.post(f"{E}/escalation/evaluate", headers=h,
                        json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak",
                              "job_key": "job-loop", "apply": True}).json()
    assert first["should_escalate"] is True
    second = client.post(f"{E}/escalation/evaluate", headers=h,
                         json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "strong",
                               "job_key": "job-loop"}).json()
    assert second["should_escalate"] is False and "limit reached" in second["reason"]

    third = client.post(f"{E}/escalation/evaluate", headers=h,
                        json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "weak",
                              "attempted_models": ["strong"]}).json()
    assert third["should_escalate"] is False
    assert "already attempted" in third["skipped"][0]["reason"]

    same = client.post(f"{E}/escalation/evaluate", headers=h,
                       json={"policy_id": esc["id"], "trigger": "validation_failed", "previous_model": "strong"}).json()
    assert same["should_escalate"] is False
    assert "just failed" in same["skipped"][0]["reason"]


def test_routing_preview_includes_escalation_dry_run(client, org):
    h = org["headers"]
    prov = mk_provider(client, h)
    acc = mk_account(client, h, prov["id"], "A")
    _model(client, h, prov["id"], "strong", input_price_per_million="0", price_verified_at="2026-12-01T00:00:00Z")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "strong"}])
    pol = mk_policy(client, h, "manual_single", [{"account_id": acc["id"], "model": "m"}],
                    escalation_policy_id=esc["id"])
    r = client.get(f"{E}/routing-policies/{pol['id']}/preview?escalation_trigger=validation_failed"
                   f"&previous_model=m", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chosen"]["model"] == "m"
    assert body["escalation"]["should_escalate"] is True
    assert body["escalation"]["selected_model"] == "strong"
    assert client.get(f"{E}/escalation/events", headers=h).json() == []


def test_job_loop_escalates_after_validation_failure(client, db_session, org, monkeypatch):
    import json

    from app.core.config import settings
    monkeypatch.setattr(settings, "AI_MODEL_PRICING_JSON", json.dumps({
        "anthropic/m1": {"input_per_mtok": "1", "output_per_mtok": "1", "currency": "USD"},
        "anthropic/m2": {"input_per_mtok": "1", "output_per_mtok": "1", "currency": "USD"},
    }))
    h = org["headers"]
    prov = mk_provider(client, h)
    a1 = mk_account(client, h, prov["id"], "A1")
    a2 = mk_account(client, h, prov["id"], "A2")
    _model(client, h, prov["id"], "m1", input_price_per_million="0", price_verified_at="2026-12-01T00:00:00Z")
    _model(client, h, prov["id"], "m2", input_price_per_million="0", price_verified_at="2026-12-01T00:00:00Z")
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "m2", "account_id": a2["id"],
                                   "reason": "output failed validation"}], max_escalations=1)
    pol = mk_policy(client, h, "manual_single", [{"account_id": a1["id"], "model": "m1"}],
                    escalation_policy_id=esc["id"])
    ko = client.post("/api/v1/knowledge", json={"canonical_name": "Escalation Topic", "object_type": "plant"},
                     headers=h).json()
    key = f"job-esc-{uuid.uuid4().hex[:8]}"
    r = client.post(f"{E}/jobs", headers=h, json={
        "job_key": key, "goal": "extract claims", "policy_id": pol["id"], "stage": "claim_extraction",
        "knowledge_object_id": ko["id"], "output_contract": "ktp_v1",
        "items": [{"key": "doc-001", "prompt": "extract claims"}]})
    assert r.status_code == 202, r.text
    job = db_session.execute(select(AIJob).where(AIJob.job_key == key)).scalar_one()
    s1 = Scripted(lambda n: (200, ok_body("not a knowledge transfer package")))
    s2 = Scripted(lambda n: (200, ok_body("still not a package")))
    res = ai_job_service.run_job(db_session, job,
                                 adapters={acct(db_session, a1).id: s1.adapter(),
                                           acct(db_session, a2).id: s2.adapter()})
    assert res["status"] == "completed_with_failures"
    assert s1.calls == 1 and s2.calls == 1
    events = db_session.execute(select(AIEscalationEvent).where(
        AIEscalationEvent.organization_id == job.organization_id,
        AIEscalationEvent.job_key == key)).scalars().all()
    assert len(events) == 1
    assert events[0].previous_model == "m1" and events[0].selected_model == "m2"
    assert events[0].trigger == "validation_failed"


def test_escalation_is_tenant_scoped(client, org, funded_register_org):
    h = org["headers"]
    esc = _esc_policy(client, h, [{"trigger": "validation_failed", "model": "x"}])
    other = funded_register_org()
    assert client.post(f"{E}/escalation/evaluate", headers=other["headers"],
                       json={"policy_id": esc["id"], "trigger": "validation_failed"}).status_code == 404
    assert client.get(f"{E}/escalation-policies", headers=other["headers"]).json()["total"] == 0



def test_escalation_falls_back_only_to_eligible_models_within_budget(client, org):
    headers = org["headers"]
    provider = mk_provider(client, headers)
    account = mk_account(client, headers, provider["id"], "A")
    _model(client, headers, provider["id"], "rejected-option", approval_status="rejected")
    _model(client, headers, provider["id"], "unavailable-option", availability="unavailable")
    _model(client, headers, provider["id"], "unpriced-option")
    _model(client, headers, provider["id"], "free-option", input_price_per_million="0",
           price_verified_at="2026-12-01T00:00:00Z", price_currency="USD")

    trigger = "validation_failed"
    policy = _esc_policy(client, headers, [
        {"trigger": trigger, "model": name}
        for name in ("rejected-option", "unavailable-option", "unpriced-option", "free-option")
    ], max_cost_per_job="1.00")
    request = {"policy_id": policy["id"], "trigger": trigger, "job_key": "budgeted-job"}
    expected = [
        "model 'rejected-option' is rejected by the administrator",
        "model 'unavailable-option' is unavailable",
        "paid escalation is not authorized by the policy (target price state: unknown); "
        "never silently switch to an unauthorized paid model",
    ]

    below_cap = client.post(f"{E}/escalation/evaluate", headers=headers,
                            json={**request, "job_cost_so_far": "0.99"})
    assert below_cap.status_code == 200, below_cap.text
    offered = below_cap.json()
    assert offered["should_escalate"] is True
    assert offered["selected_model"] == "free-option"
    assert offered["selected_account_id"] == account["id"]
    assert offered["paid_state"] == "free"
    assert [entry["reason"] for entry in offered["skipped"]] == expected

    at_cap = client.post(f"{E}/escalation/evaluate", headers=headers,
                         json={**request, "job_cost_so_far": "1.00", "apply": True})
    assert at_cap.status_code == 200, at_cap.text
    refused = at_cap.json()
    assert refused["should_escalate"] is False
    assert [entry["reason"] for entry in refused["skipped"]] == [*expected, "escalation cost cap reached"]
    events = client.get(f"{E}/escalation/events", headers=headers, params={"job_key": "budgeted-job"})
    assert events.status_code == 200, events.text
    assert events.json() == []


def test_escalation_respects_credential_health_and_background_permissions(client, org, db_session):
    from app.models.ai_center import AIEscalationPolicy
    from app.services import ai_escalation_service as escalation

    headers = org["headers"]
    organization_id = uuid.UUID(org["organization"]["id"])
    provider = mk_provider(client, headers)
    account = acct(db_session, mk_account(client, headers, provider["id"], "restricted"))
    _model(client, headers, provider["id"], "candidate", input_price_per_million="0",
           price_verified_at="2026-12-01T00:00:00Z", price_currency="USD")
    trigger = "validation_failed"
    rule = {"trigger": trigger, "account_id": str(account.id), "model": "candidate", "reason": None}
    policy = db_session.get(AIEscalationPolicy, uuid.UUID(_esc_policy(client, headers, [rule])["id"]))

    def evaluate(**options):
        return escalation.evaluate(db_session, organization_id=organization_id, policy=policy,
                                   trigger=trigger, **options)

    def denied(reason, **options):
        decision = evaluate(**options)
        assert decision["should_escalate"] is False
        assert decision["skipped"] == [{"rule": rule, "reason": reason}]

    assert evaluate()["selected_account_id"] == str(account.id)
    denied("account is not allowed by the tenant's background policy", forbidden={account.id})
    denied("model 'candidate' was already attempted for this job", attempted_models={"candidate"})
    account.enabled = False
    denied("account disabled")
    account.enabled = True
    account.health_status = "auth_failed"
    denied("account health is auth_failed")
    account.credential_ciphertext = None
    denied("no credential stored")
    policy.enabled = False
    decision = evaluate()
    assert not decision["should_escalate"]
    assert decision["reason"] == "escalation policy is disabled"
    with pytest.raises(ValueError, match="unknown escalation trigger"):
        escalation.evaluate(db_session, organization_id=organization_id, policy=policy, trigger="invalid")
