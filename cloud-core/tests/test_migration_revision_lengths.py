"""Guard Alembic's fixed-width version table from oversized revision ids."""
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


ALEMBIC_VERSION_ID_MAX_LENGTH = 32


def test_migration_revision_ids_fit_alembic_version_column():
    cloud_core = Path(__file__).resolve().parents[1]
    config = Config()
    config.set_main_option("script_location", str(cloud_core / "migrations"))
    scripts = ScriptDirectory.from_config(config)

    oversized = [
        revision.revision
        for revision in scripts.walk_revisions()
        if len(revision.revision) > ALEMBIC_VERSION_ID_MAX_LENGTH
    ]

    assert oversized == [], (
        "Alembic version_num is VARCHAR(32); shorten these revision IDs: "
        + ", ".join(sorted(oversized))
    )
