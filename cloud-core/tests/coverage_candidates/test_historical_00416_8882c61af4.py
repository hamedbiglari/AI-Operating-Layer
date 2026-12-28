from datetime import datetime, timezone
import uuid

from sqlalchemy import select

from app.models.visibility_budget import VisibilityBudget
from app.services.visibility_service import get_or_create_budget, reconcile_budget


def _organization_id(org: dict) -> uuid.UUID:
    nested = org.get("organization")
    candidates = [
        org.get("organization_id"),
        org.get("org_id"),
        org.get("id"),
        nested.get("id") if isinstance(nested, dict) else None,
    ]
    for value in candidates:
        if value:
            return uuid.UUID(str(value))
    raise AssertionError("register_org fixture did not expose an organization id")


def test_reconcile_budget_creates_safe_default_for_unseen_period(
    db_session, register_org
) -> None:
    org = register_org()
    organization_id = _organization_id(org)
    period_key = "2025-02"
    reconciled_at = datetime(2025, 2, 20, 12, 0, tzinfo=timezone.utc)

    existing = db_session.execute(
        select(VisibilityBudget).where(
            VisibilityBudget.organization_id == organization_id,
            VisibilityBudget.period_key == period_key,
        )
    ).scalar_one_or_none()
    assert existing is None

    budget = reconcile_budget(
        db_session,
        organization_id=organization_id,
        period_key=period_key,
        reconciled_at=reconciled_at,
    )

    assert budget.organization_id == organization_id
    assert budget.period_key == period_key
    assert float(budget.period_limit) == 0.0
    assert float(budget.period_spent) == 0.0
    assert budget.last_reconciled_at is not None
    assert budget.last_reconciled_at.replace(tzinfo=None) == reconciled_at.replace(
        tzinfo=None
    )

    db_session.expire_all()
    persisted = db_session.execute(
        select(VisibilityBudget).where(
            VisibilityBudget.organization_id == organization_id,
            VisibilityBudget.period_key == period_key,
        )
    ).scalar_one()
    assert persisted.id == budget.id
    assert float(persisted.period_spent) == 0.0


def test_reconcile_budget_overwrites_stale_spend_on_existing_period(
    db_session, register_org
) -> None:
    org = register_org()
    organization_id = _organization_id(org)
    period_key = "2025-03"
    reconciled_at = datetime(2025, 3, 15, 9, 30, tzinfo=timezone.utc)

    budget = get_or_create_budget(
        db_session, organization_id=organization_id, period_key=period_key
    )
    budget.period_spent = 12.34
    db_session.commit()

    result = reconcile_budget(
        db_session,
        organization_id=organization_id,
        period_key=period_key,
        reconciled_at=reconciled_at,
    )

    assert result.id == budget.id
    assert result.period_key == period_key
    assert float(result.period_limit) == 0.0
    assert float(result.period_spent) == 0.0
    assert result.last_reconciled_at is not None
    assert result.last_reconciled_at.replace(tzinfo=None) == reconciled_at.replace(
        tzinfo=None
    )
