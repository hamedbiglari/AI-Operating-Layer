"""Regression coverage for _restore_references_safe empty FK constraints."""

from types import SimpleNamespace
from uuid import UUID

import pytest

from app.services import account_backup_service as backup


USER_ID = UUID(int=101)
ORG_ID = UUID(int=102)


class NoDatabaseAccess:
    """Fail if the function unexpectedly touches the database."""

    def __getattr__(self, name):
        raise AssertionError(f"Unexpected database access: {name}")


class TableWithEmptyForeignKeyConstraint:
    foreign_key_constraints = (SimpleNamespace(elements=()),)
    c = {}


@pytest.mark.parametrize(
    ("require_account_parent", "expected"),
    [
        (False, (True, False)),
        (True, (False, False)),
    ],
)
def test_restore_references_safe_skips_constraint_without_elements(
    require_account_parent,
    expected,
):
    result = backup._restore_references_safe(
        NoDatabaseAccess(),
        TableWithEmptyForeignKeyConstraint(),
        {"id": str(USER_ID)},
        archive_rows={},
        accepted_rows={},
        user_id=USER_ID,
        organization_id=ORG_ID,
        require_account_parent=require_account_parent,
    )

    assert result == expected
