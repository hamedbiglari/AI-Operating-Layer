"""
Alembic environment.

The database URL is always sourced from app.core.config.settings (i.e.
the environment), never duplicated inside alembic.ini. Target metadata
is app.db.base.Base.metadata so `alembic revision --autogenerate` picks
up every ORM model imported in app.models.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from app.core.config import settings
from app.db.base import Base

# Importing app.models registers every ORM model on Base.metadata before
# autogenerate runs. app/models/__init__.py is the single place new model
# modules must be added — see the Phase 0 review finding this fixes.
import app.models  # noqa: F401

config = context.config
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _reflect_delete_columns(connection, impl):
    """Recover PostgreSQL 15+ SET NULL column lists lost by SQLAlchemy 2.0.35."""
    if connection.dialect.name != "postgresql" or connection.dialect.server_version_info < (15,):
        return
    original = impl.correct_for_autogen_foreignkeys
    actions = None

    def correct(conn_fks, metadata_fks):
        nonlocal actions
        original(conn_fks, metadata_fks)
        if not any(fk.ondelete == "SET NULL" for fk in conn_fks):
            return
        if actions is None:
            rows = connection.execute(text("""
                SELECT r.relname, c.conname, string_agg(quote_ident(a.attname), ', ' ORDER BY k.pos)
                FROM pg_catalog.pg_constraint c
                JOIN pg_catalog.pg_class r ON r.oid = c.conrelid
                CROSS JOIN LATERAL unnest(c.confdelsetcols) WITH ORDINALITY k(num, pos)
                JOIN pg_catalog.pg_attribute a ON a.attrelid = r.oid AND a.attnum = k.num
                WHERE c.contype = 'f' AND c.confdeltype = 'n'
                  AND r.relnamespace = current_schema()::regnamespace
                GROUP BY r.relname, c.conname
            """))
            actions = {(table, name): "SET NULL" for table, name, columns in rows}
        for fk in conn_fks:
            if fk.ondelete == "SET NULL" and fk.table.schema in (None, connection.dialect.default_schema_name):
                fk.ondelete = actions.get((fk.table.name, fk.name), fk.ondelete)

    impl.correct_for_autogen_foreignkeys = correct


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            _reflect_delete_columns(connection, context.get_context().impl)
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
