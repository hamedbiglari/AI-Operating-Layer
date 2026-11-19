"""Allow archiving terminal execution error text while retaining execution facts."""

from importlib import import_module

import sqlalchemy as sa
from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def _original_guard() -> str:
    migration = import_module("migrations.versions.0020_ai_center")
    return next(statement for statement in migration._UP
                if "CREATE OR REPLACE FUNCTION ai_executions_immutable_terminal" in statement)


def _archive_kinds(kinds: str) -> None:
    op.drop_constraint("archive_record_kind", "archived_audit_logs", type_="check")
    op.create_check_constraint("archive_record_kind", "archived_audit_logs",
                               f"record_kind IN ({kinds})")


def upgrade() -> None:
    _archive_kinds("'audit_log', 'wallet_note', 'execution_error'")
    original = _original_guard()
    if original.count("    BEGIN\n") != 1:
        raise RuntimeError("Unexpected execution immutability guard definition.")
    guard = original.replace("    BEGIN\n", """    BEGIN
        IF OLD.status <> 'running' AND OLD.error_message IS NOT NULL AND NEW.error_message IS NULL
           AND (to_jsonb(NEW) - 'error_message') = (to_jsonb(OLD) - 'error_message')
           AND EXISTS (
               SELECT 1 FROM archived_audit_logs AS archive
               WHERE archive.id = OLD.id AND archive.organization_id = OLD.organization_id
                 AND archive.record_kind = 'execution_error'
                 AND archive.snapshot = jsonb_build_object('error_message', OLD.error_message)
           ) THEN
            RETURN NEW;
        END IF;
""", 1)
    op.execute(sa.text(guard))


def downgrade() -> None:
    op.execute("LOCK TABLE ai_executions, archived_audit_logs IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM archived_audit_logs WHERE record_kind = 'execution_error')"
    )):
        raise RuntimeError("Cannot downgrade while archived execution errors exist.")
    op.execute(sa.text(_original_guard()))
    _archive_kinds("'audit_log', 'wallet_note'")
