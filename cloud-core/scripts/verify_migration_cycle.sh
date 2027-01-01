#!/usr/bin/env bash
# Verifies the full Alembic migration chain runs cleanly in both
# directions: base -> head -> base -> head. This is deliberately a
# standalone script, NOT a pytest test: cycling the schema with DDL
# (dropping/recreating every table) is incompatible with running
# alongside the transactional, per-test-isolated pytest suite (see
# tests/conftest.py) against the same database — interleaving the two
# would drop tables out from under an in-flight test transaction.
#
# Run this against a real (ideally disposable) Postgres database:
#   DATABASE_URL=postgresql+psycopg://... ./scripts/verify_migration_cycle.sh
# It uses whatever DATABASE_URL is set in the environment or .env.
#
# The branch coverage job supplies a fresh database and a report directory.
# Local invocations can still use the standalone check without coverage.py.

set -euo pipefail
cd "$(dirname "$0")/.."

migrate() {
    if [[ -n "${AIOL_MIGRATION_REPORT_DIR:-}" ]]; then
        python -m coverage run --parallel-mode --branch --source=migrations -m alembic "$@"
    else
        alembic "$@"
    fi
}

snapshot() {
    if [[ -n "${AIOL_MIGRATION_REPORT_DIR:-}" ]]; then
        # pg_dump generates a new random psql restriction token on every run.
        pg_dump --schema-only --no-owner --no-privileges |
            sed -E '/^\\(un)?restrict /d' > "$AIOL_MIGRATION_REPORT_DIR/schema-$1.sql"
    fi
}

echo "=== [1/4] Upgrade to head (from whatever state the DB is in) ==="
migrate upgrade head
snapshot before

echo "=== [2/4] Downgrade all the way to base ==="
migrate downgrade base

echo "=== [3/4] Confirm no application tables remain ==="
python - <<'PY'
from sqlalchemy import create_engine, inspect, text
from app.core.config import settings

engine = create_engine(settings.DATABASE_URL)
with engine.connect() as conn:
    if conn.scalar(text("SELECT count(*) FROM alembic_version")) != 0:
        raise SystemExit("FAIL: migration revision remains at base")
inspector = inspect(engine)
tables = set(inspector.get_table_names()) - {"alembic_version"}
if tables:
    raise SystemExit(f"FAIL: tables still present after downgrade base: {sorted(tables)}")
print("OK: no application tables remain")
PY

echo "=== [4/4] Upgrade back to head ==="
migrate upgrade head
snapshot after

echo "=== Migration cycle verified: base -> head -> base -> head ==="
