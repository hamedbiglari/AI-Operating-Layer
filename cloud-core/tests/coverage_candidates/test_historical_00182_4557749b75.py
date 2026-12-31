"""Regression tests for demand_service.import_gsc_export."""
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models.demand import DemandSignal
from app.services.demand_service import MAX_IMPORT_ROWS, import_gsc_export

D = "/api/v1/demand"
GSC_CSV = (
    "Top queries,Clicks,Impressions,CTR,Position\n"
    "toranjebin benefits,12,340,3.53%,7.2\n"
    "buy toranjebin online,4,120,3.33%,11.5\n"
    ",1,1,1%,1\n"
).encode()


def _org_id(org):
    return uuid.UUID(str(org["organization"]["id"]))


def _post_import(client, org, content, period_label="2026-08"):
    return client.post(
        f"{D}/import/gsc-export",
        headers=org["headers"],
        files={"file": ("queries.csv", content, "text/csv")},
        data={"period_label": period_label},
    )


def test_gsc_export_import_normalises_and_keeps_the_raw_row(client: TestClient, register_org) -> None:
    org = register_org()
    r = _post_import(client, org, GSC_CSV)
    assert r.status_code == 201, r.text
    assert r.json() == {
        "source_type": "gsc_export",
        "created": 2,
        "updated": 0,
        "skipped_empty": 1,
    }

    items = client.get(
        f"{D}/signals?source_type=gsc_export&sort_by=impressions&sort_dir=desc",
        headers=org["headers"],
    ).json()["items"]
    top = items[0]
    assert top["query_text"] == "toranjebin benefits"
    assert top["impressions"] == 340
    assert top["clicks"] == 12
    assert abs(float(top["ctr"]) - 0.0353) < 1e-6
    assert float(top["position"]) == 7.2
    assert top["searches"] is None

    again = _post_import(client, org, GSC_CSV).json()
    assert again["created"] == 0
    assert again["updated"] == 2


def test_import_gsc_export_rejects_non_utf8_content(db_session, register_org) -> None:
    org = register_org()
    with pytest.raises(HTTPException) as exc:
        import_gsc_export(
            db_session,
            organization_id=_org_id(org),
            content=b"\xff\xfe\x00",
        )

    assert exc.value.status_code == 422
    assert "UTF-8 CSV" in exc.value.detail


def test_import_gsc_export_requires_query_column(db_session, register_org) -> None:
    org = register_org()
    content = b"Clicks,Impressions,CTR,Position\n1,2,0.03,1\n"

    with pytest.raises(HTTPException) as exc:
        import_gsc_export(
            db_session,
            organization_id=_org_id(org),
            content=content,
        )

    assert exc.value.status_code == 422
    assert "No 'Query' / 'Top queries' column found." in exc.value.detail




def test_import_gsc_export_keeps_non_percent_ctr(db_session, register_org) -> None:
    org = register_org()
    content = b"Query,Clicks,Impressions,CTR,Position\nplain ctr,3,100,0.0353,4.5\n"

    result = import_gsc_export(
        db_session,
        organization_id=_org_id(org),
        content=content,
        period_label="2026-09",
    )

    assert result == {
        "source_type": "gsc_export",
        "created": 1,
        "updated": 0,
        "skipped_empty": 0,
    }

    signal = db_session.execute(
        select(DemandSignal).where(
            DemandSignal.organization_id == _org_id(org),
            DemandSignal.source_type == "gsc_export",
        )
    ).scalar_one()
    assert signal.query_text == "plain ctr"
    assert float(signal.ctr) == pytest.approx(0.0353)
    assert signal.raw["CTR"] == "0.0353"
