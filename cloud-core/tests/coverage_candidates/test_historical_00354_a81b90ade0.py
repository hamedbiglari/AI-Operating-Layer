import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.enums import VisibilityPlatform
from app.models.visibility import VisibilityTest
from app.services import visibility_service


def _observe(client, headers, **overrides):
    payload = {
        "platform": "chatgpt",
        "test_type": "brand_query",
        "prompt": f"prompt-{uuid.uuid4().hex}",
        "tested_at": datetime.now(timezone.utc).isoformat(),
    }
    payload.update(overrides)
    response = client.post(
        "/api/v1/visibility/observations", json=payload, headers=headers
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _row_by_prompt(db_session, prompt):
    db_session.expire_all()
    return db_session.execute(
        select(VisibilityTest).where(VisibilityTest.prompt == prompt)
    ).scalar_one()


def _non_manual_collection_value():
    column_type = VisibilityTest.__table__.c.collection_method.type
    enum_class = getattr(column_type, "enum_class", None)
    if enum_class is not None:
        for member in enum_class:
            if getattr(member, "value", member) != "manual_paste":
                return member
    for value in getattr(column_type, "enums", ()) or ():
        if value != "manual_paste":
            return value
    raise AssertionError("VisibilityTest.collection_method has no non-manual value")


def _make_non_manual(db_session, row):
    row.collection_method = _non_manual_collection_value()
    db_session.commit()
    db_session.refresh(row)
    assert getattr(row.collection_method, "value", row.collection_method) != "manual_paste"


def test_summarise_platform_filter_counts_only_requested_platform(
    client, register_org, db_session
):
    org = register_org()
    platforms = [platform.value for platform in VisibilityPlatform]
    assert len(platforms) >= 2
    first_platform, second_platform = platforms[0], platforms[1]
    first_prompt = f"first-{uuid.uuid4().hex}"
    second_prompt = f"second-{uuid.uuid4().hex}"

    _observe(
        client,
        org["headers"],
        platform=first_platform,
        prompt=first_prompt,
        mentioned="present",
    )
    _observe(
        client,
        org["headers"],
        platform=second_platform,
        prompt=second_prompt,
        mentioned="absent",
    )

    second_row = _row_by_prompt(db_session, second_prompt)
    summary = visibility_service.summarise(
        db_session,
        organization_id=second_row.organization_id,
        platform=VisibilityPlatform(second_platform),
    )

    assert summary["observation_count"] == 1
    assert [entry["platform"] for entry in summary["by_platform"]] == [
        second_platform
    ]
    assert summary["signals"]["mentioned"] == {
        "present": 0,
        "absent": 1,
        "not_checked": 0,
        "checked": 1,
    }


def test_summarise_omits_unchecked_caveat_when_every_signal_was_examined(
    client, register_org, db_session
):
    org = register_org()
    prompt = f"all-checked-{uuid.uuid4().hex}"
    _observe(
        client,
        org["headers"],
        prompt=prompt,
        mentioned="present",
        cited="absent",
        recommended="present",
        product_present="absent",
        url_present="present",
    )

    row = _row_by_prompt(db_session, prompt)
    summary = visibility_service.summarise(
        db_session, organization_id=row.organization_id
    )
    caveats = " ".join(summary["caveats"]).lower()

    assert "no observation examined" not in caveats
    assert "not a measure of overall visibility" in caveats
    assert all(signal["checked"] == 1 for signal in summary["signals"].values())


def test_summarise_omits_manual_only_caveat_for_non_manual_collection(
    client, register_org, db_session
):
    org = register_org()
    prompt = f"non-manual-{uuid.uuid4().hex}"
    _observe(client, org["headers"], prompt=prompt, mentioned="present")

    row = _row_by_prompt(db_session, prompt)
    _make_non_manual(db_session, row)
    summary = visibility_service.summarise(
        db_session, organization_id=row.organization_id
    )
    caveats = " ".join(summary["caveats"]).lower()

    assert "entered manually" not in caveats
    assert "no observation examined" in caveats
    assert "manual_paste" not in summary["by_collection_method"]
    assert summary["observation_count"] == 1


def test_summarise_reports_manual_only_and_unchecked_signals(
    client, register_org, db_session
):
    org = register_org()
    prompt = f"manual-only-{uuid.uuid4().hex}"
    _observe(client, org["headers"], prompt=prompt, mentioned="present")

    row = _row_by_prompt(db_session, prompt)
    summary = visibility_service.summarise(
        db_session, organization_id=row.organization_id
    )
    caveats = " ".join(summary["caveats"]).lower()

    assert "all observations were entered manually" in caveats
    assert "no observation examined:" in caveats
    assert "cited" in caveats
    assert "either way" in caveats
    assert summary["signals"]["mentioned"]["checked"] == 1
    assert summary["signals"]["cited"]["checked"] == 0
