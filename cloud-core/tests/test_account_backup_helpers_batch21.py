"""Regression coverage for account backup conversion and ownership helpers."""

import enum
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Uuid,
    insert,
)
from sqlalchemy.types import NullType

from app.services import account_backup_service as backup


USER = UUID(int=1)
ORG = UUID(int=2)
OTHER_USER = UUID(int=3)
OTHER_ORG = UUID(int=4)


class SampleState(enum.Enum):
    ACTIVE = "active"
    CLOSED = "closed"


class SerializableValue:
    def __str__(self):
        return "stable-value"


@pytest.mark.parametrize(
    "value,expected",
    [
        (SampleState.ACTIVE, "active"),
        (SerializableValue(), "stable-value"),
        (Decimal("12.50"), "12.50"),
        (memoryview(b"abc"), {
            "encoding": "base64",
            "data": "YWJj",
        }),
        (USER, str(USER)),
        (date(2026, 1, 1), "2026-01-01"),
    ],
)
def test_safe_serialization(value, expected):
    assert backup._safe(value) == expected


def test_safe_removes_nested_sensitive_fields():
    value = {
        "name": "sample",
        "apiKey": "synthetic-secret",
        "nested": {
            "password": "synthetic-password",
            "count": 7,
        },
    }

    assert backup._safe(value) == {
        "name": "sample",
        "nested": {"count": 7},
    }


@pytest.mark.parametrize(
    "column_type,value,expected",
    [
        (Date(), "2026-01-02", date(2026, 1, 2)),
        (
            DateTime(),
            "2026-01-02T03:04:05",
            datetime(2026, 1, 2, 3, 4, 5),
        ),
        (Numeric(), "12.50", Decimal("12.50")),
        (Uuid(), str(USER), USER),
        (
            LargeBinary(),
            {"encoding": "base64", "data": "YWJj"},
            b"abc",
        ),
        (Enum(SampleState), "active", SampleState.ACTIVE),
        (Enum(SampleState), SampleState.CLOSED, SampleState.CLOSED),
        (NullType(), "unchanged", "unchanged"),
        (String(), None, None),
    ],
)
def test_restore_value_conversion(column_type, value, expected):
    column = Column("value", column_type)

    result = backup._restore_value(column, value)

    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    "column_type,value",
    [
        (Date(), "not-a-date"),
        (DateTime(), "not-a-datetime"),
        (Uuid(), "invalid-uuid"),
        (Enum(SampleState), "unknown-state"),
        (
            LargeBinary(),
            {"encoding": "base64", "data": "%%%"},
        ),
    ],
)
def test_restore_value_rejects_invalid_input(column_type, value):
    column = Column("value", column_type)

    with pytest.raises(ValueError):
        backup._restore_value(column, value)


@pytest.fixture
def parent_table(db_session):
    metadata = MetaData()

    table = Table(
        "batch21_owned_parent",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("organization_id", Uuid(), nullable=False),
        Column("user_id", Uuid(), nullable=True),
        Column("owner_user_id", Uuid(), nullable=True),
        prefixes=["TEMPORARY"],
    )

    table.create(bind=db_session.connection())

    db_session.execute(
        insert(table),
        [
            {
                "id": 1,
                "organization_id": ORG,
                "user_id": USER,
                "owner_user_id": None,
            },
            {
                "id": 2,
                "organization_id": OTHER_ORG,
                "user_id": USER,
                "owner_user_id": None,
            },
            {
                "id": 3,
                "organization_id": ORG,
                "user_id": OTHER_USER,
                "owner_user_id": None,
            },
            {
                "id": 4,
                "organization_id": ORG,
                "user_id": USER,
                "owner_user_id": OTHER_USER,
            },
            {
                "id": 5,
                "organization_id": ORG,
                "user_id": None,
                "owner_user_id": USER,
            },
            {
                "id": 6,
                "organization_id": ORG,
                "user_id": None,
                "owner_user_id": None,
            },
        ],
    )

    try:
        yield table
    finally:
        table.drop(
            bind=db_session.connection(),
            checkfirst=True,
        )


@pytest.mark.parametrize(
    "remote_values,expected",
    [
        ({"id": 1}, True),
        ({"id": 2}, False),
        ({"id": 3}, False),
        ({"id": 4}, False),
        ({"id": 5}, True),
        ({"id": 6}, False),
        ({"id": 999}, False),
        ({"id": None}, False),
        ({"unknown_column": 1}, False),
    ],
)
def test_restore_parent_ownership(
    db_session,
    parent_table,
    remote_values,
    expected,
):
    result = backup._restore_parent_exists(
        db_session,
        parent_table,
        remote_values,
        USER,
        ORG,
    )

    assert result is expected


def test_restore_parent_without_owner_columns(db_session):
    table = Table(
        "batch21_org_parent",
        MetaData(),
        Column("id", Integer, primary_key=True),
        Column("organization_id", Uuid(), nullable=False),
        prefixes=["TEMPORARY"],
    )

    table.create(bind=db_session.connection())

    try:
        db_session.execute(
            insert(table),
            {"id": 1, "organization_id": ORG},
        )

        assert backup._restore_parent_exists(
            db_session, table, {"id": 1}, USER, ORG
        ) is True

    finally:
        table.drop(bind=db_session.connection())


def test_restore_parent_without_organization(db_session):
    table = Table(
        "batch21_global_parent",
        MetaData(),
        Column("id", Integer, primary_key=True),
        prefixes=["TEMPORARY"],
    )

    table.create(bind=db_session.connection())

    try:
        db_session.execute(insert(table), {"id": 1})

        assert backup._restore_parent_exists(
            db_session, table, {"id": 1}, USER, ORG
        ) is True

    finally:
        table.drop(bind=db_session.connection())


def validate_reference(
    db,
    table,
    row,
    *,
    archive=None,
    accepted=None,
    require_parent=False,
):
    return backup._restore_references_safe(
        db,
        table,
        row,
        archive_rows=archive or {},
        accepted_rows=accepted or {},
        user_id=USER,
        organization_id=ORG,
        require_account_parent=require_parent,
    )


@pytest.mark.parametrize(
    "nullable,identity,expected,expected_identity",
    [
        (True, USER, (True, False), USER),
        (True, OTHER_USER, (True, False), None),
        (False, OTHER_USER, (False, False), OTHER_USER),
        (False, USER, (True, False), USER),
    ],
)
def test_restore_user_reference(
    nullable,
    identity,
    expected,
    expected_identity,
):
    metadata = MetaData()

    Table(
        "users",
        metadata,
        Column("id", Uuid(), primary_key=True),
    )

    child = Table(
        "child",
        metadata,
        Column(
            "author_id",
            Uuid(),
            ForeignKey("users.id"),
            nullable=nullable,
        ),
    )

    row = {"author_id": identity}

    assert validate_reference(None, child, row) == expected
    assert row["author_id"] == expected_identity


@pytest.mark.parametrize(
    "parent_name,remote_column,identity,expected",
    [
        ("organizations", "id", ORG, (True, False)),
        ("organizations", "id", OTHER_ORG, (False, False)),
        ("organizations", "organization_id", ORG, (True, False)),
        (
            "organizations",
            "organization_id",
            OTHER_ORG,
            (False, False),
        ),
        ("users", "organization_id", ORG, (True, False)),
        ("users", "organization_id", OTHER_ORG, (False, False)),
    ],
)
def test_restore_organization_reference(
    parent_name,
    remote_column,
    identity,
    expected,
):
    metadata = MetaData()

    Table(
        parent_name,
        metadata,
        Column(remote_column, Uuid(), primary_key=True),
    )

    child = Table(
        "child",
        metadata,
        Column(
            "tenant_ref",
            Uuid(),
            ForeignKey(f"{parent_name}.{remote_column}"),
        ),
    )

    row = {"tenant_ref": identity}

    assert validate_reference(None, child, row) == expected


def test_restore_nullable_composite_reference():
    metadata = MetaData()

    Table(
        "parents",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("scope", Integer, primary_key=True),
    )

    child = Table(
        "children",
        metadata,
        Column("parent_id", Integer),
        Column("parent_scope", Integer),
        ForeignKeyConstraint(
            ["parent_id", "parent_scope"],
            ["parents.id", "parents.scope"],
        ),
    )

    row = {"parent_id": 1, "parent_scope": None}

    assert validate_reference(None, child, row) == (True, False)

    assert validate_reference(
        None, child, row, require_parent=True
    ) == (False, False)


def test_restore_archive_parent_states():
    metadata = MetaData()

    Table(
        "parents",
        metadata,
        Column("id", Integer, primary_key=True),
    )

    child = Table(
        "children",
        metadata,
        Column(
            "parent_id",
            Integer,
            ForeignKey("parents.id"),
        ),
    )

    row = {"parent_id": 1}

    assert validate_reference(
        None,
        child,
        row,
        archive={"parents": [{"id": 1}]},
        require_parent=True,
    ) == (False, True)

    assert validate_reference(
        None,
        child,
        row,
        accepted={"parents": [{"id": 1}]},
        require_parent=True,
    ) == (True, False)


@pytest.mark.parametrize(
    "parent_id,expected",
    [
        (1, (True, False)),
        (2, (False, False)),
        (3, (False, False)),
        (4, (False, False)),
        (999, (False, False)),
    ],
)
def test_restore_existing_database_parent(
    db_session,
    parent_table,
    parent_id,
    expected,
):
    child = Table(
        "batch21_child",
        parent_table.metadata,
        Column(
            "parent_id",
            Integer,
            ForeignKey(f"{parent_table.name}.id"),
        ),
    )

    assert validate_reference(
        db_session,
        child,
        {"parent_id": parent_id},
    ) == expected