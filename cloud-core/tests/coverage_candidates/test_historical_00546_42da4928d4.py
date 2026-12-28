"""Regression coverage for the workspace trigger-installation guard."""
from __future__ import annotations

from sqlalchemy import Column, Integer, MetaData, Table, event, text

from app.models.workspace import _after_create


def test_after_create_returns_early_when_workspace_versions_table_is_absent(db_session):
    connection = db_session.connection()
    metadata = MetaData()
    Table("workspace_commands", metadata, Column("id", Integer, primary_key=True))
    Table(
        "workspace_command_versions_archive",
        metadata,
        Column("id", Integer, primary_key=True),
    )

    executed_statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        executed_statements.append(statement)

    event.listen(connection, "before_cursor_execute", capture)
    try:
        _after_create(metadata, connection)

        assert executed_statements == []
        assert connection.execute(text("SELECT 1")).scalar() == 1
    finally:
        event.remove(connection, "before_cursor_execute", capture)
