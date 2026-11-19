"""Archive removable wallet notes without changing financial facts."""

import sqlalchemy as sa
from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


def _install_guard(archive_exception: str = "") -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION wallet_ledger_append_only() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'DELETE' AND NOT EXISTS (
            SELECT 1 FROM organizations WHERE id = OLD.organization_id
          ) THEN
            RETURN OLD;
          END IF;
    """ + archive_exception + """
          RAISE EXCEPTION 'wallet ledger is append-only (% refused)', TG_OP;
        END; $$ LANGUAGE plpgsql;
    """)


def upgrade() -> None:
    op.add_column("archived_audit_logs", sa.Column(
        "record_kind", sa.String(24), nullable=False, server_default="audit_log",
    ))
    op.create_check_constraint("archive_record_kind", "archived_audit_logs",
                               "record_kind IN ('audit_log', 'wallet_note')")
    _install_guard("""
          IF TG_OP = 'UPDATE' AND OLD.note IS NOT NULL AND NEW.note IS NULL
             AND NOT (OLD.entry_type = 'release' AND OLD.note = 'hold closed at settlement')
             AND (to_jsonb(NEW) - 'note') = (to_jsonb(OLD) - 'note')
             AND EXISTS (
               SELECT 1 FROM archived_audit_logs AS archive
               WHERE archive.id = OLD.id AND archive.organization_id = OLD.organization_id
                 AND archive.record_kind = 'wallet_note'
                 AND archive.snapshot = jsonb_build_object('note', OLD.note)
             ) THEN
            RETURN NEW;
          END IF;
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE wallet_ledger_entries, archived_audit_logs IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM archived_audit_logs WHERE record_kind = 'wallet_note')"
    )):
        raise RuntimeError("Cannot downgrade while archived wallet notes exist.")
    _install_guard()
    op.drop_constraint("archive_record_kind", "archived_audit_logs", type_="check")
    op.drop_column("archived_audit_logs", "record_kind")
