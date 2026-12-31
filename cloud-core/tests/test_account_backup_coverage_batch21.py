"""Focused coverage for account backup ownership checks."""
from uuid import UUID

from sqlalchemy import Column, MetaData, String, Table

from app.services import account_backup_service as backup


def test_restore_directly_owned_rejects_row_from_another_organization():
    table = Table(
        "owned_records",
        MetaData(),
        Column("organization_id", String),
        Column("user_id", String),
    )
    user_id = UUID("00000000-0000-0000-0000-000000000001")
    organization_id = UUID("00000000-0000-0000-0000-000000000002")
    other_organization_id = UUID("00000000-0000-0000-0000-000000000003")
    row = {"organization_id": other_organization_id, "user_id": user_id}

    assert backup._restore_directly_owned(table, row, user_id, organization_id) is False

    row["organization_id"] = organization_id
    assert backup._restore_directly_owned(table, row, user_id, organization_id) is True


def test_security_and_promotion_records_are_never_portable():
    for name in ("password_reset_requests", "promotional_budgets", "promotional_postings"):
        assert name in backup._EXCLUDED_TABLES
        assert backup._restore_table_excluded(name, Table(name, MetaData(), Column("user_id", String)))
