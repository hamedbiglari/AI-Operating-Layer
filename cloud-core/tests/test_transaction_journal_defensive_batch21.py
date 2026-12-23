
"""Defensive transaction journal callback regression."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import engine
from app.services.transaction_journal import (
    get_transaction_journal,
)


def test_commit_callback_without_active_transaction():
    with Session(engine) as db:
        journal = get_transaction_journal(db)

        assert db.get_transaction() is None
        assert db.get_nested_transaction() is None

        # Directly verify the defensive callback contract.
        journal.on_commit(db)

        assert not journal.committed
        assert not journal.entries
        assert not journal.errors

        # A subsequent real transaction must still work.
        db.execute(text("SELECT 1"))

        effects = ["temporary"]
        journal.register(
            lambda: effects.remove("temporary")
        )

        db.rollback()

        assert effects == []
        assert not journal.entries
        assert not journal.committed
        assert not journal.errors
