"""Regression tests for visibility_service.release_reservation."""

import uuid

import pytest
from sqlalchemy import select

from app.models.visibility_budget import VisibilityBudget
from app.services.visibility_service import release_reservation


def _create_budget(client, headers, limit):
    response = client.put(
        "/api/v1/visibility/budget",
        json={"period_limit": limit, "currency": "USD"},
        headers=headers,
    )
    assert response.status_code < 300, response.text


@pytest.mark.parametrize("amount", [0.0, -2.5])
def test_release_reservation_ignores_non_positive_amounts(
    client, register_org, db_session, amount
):
    org = register_org()
    limit = round(1000.0 + (uuid.uuid4().int % 900000) / 100.0, 2)
    _create_budget(client, org["headers"], limit)

    budget = db_session.execute(
        select(VisibilityBudget).where(VisibilityBudget.period_limit == limit)
    ).scalars().one()
    before = budget.period_spent

    result = release_reservation(
        db_session,
        organization_id=budget.organization_id,
        amount=amount,
        period_key=budget.period_key,
    )

    assert result is None
    db_session.refresh(budget)
    assert budget.period_spent == before
