"""In-memory compensation journal for SQLAlchemy transactions.

The journal coordinates filesystem staging with database transaction outcomes.
It is not itself a durable log: callers register idempotent undo and commit
callbacks, and durable recovery resolves any staged work left behind by a
process crash or an ambiguous commit outcome.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import event

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Action:
    undo: object
    commit: object | None = None
    release: object | None = None


class TransactionJournal:

    def __init__(self, session):
        self.session = session
        self.entries = {}
        self.committed = set()
        self.commit_attempted = set()
        self.errors = []
        event.listen(session, "before_commit", self.on_before_commit)
        event.listen(session, "after_commit", self.on_commit)
        event.listen(session, "after_transaction_end", self.on_end)

    def _current_transaction(self):
        return self.session.get_nested_transaction() or self.session.get_transaction()

    def register(self, undo, commit=None, release=None):
        tx = self._current_transaction()
        if tx is None:
            raise RuntimeError("Active transaction required")
        self.entries.setdefault(tx, []).append(_Action(undo, commit, release))

    def on_before_commit(self, session):
        tx = self._current_transaction()
        if tx is not None:
            self.commit_attempted.add(tx)

    def on_commit(self, session):
        tx = self._current_transaction()
        if tx is not None:
            self.committed.add(tx)

    def on_end(self, session, tx):
        actions = self.entries.pop(tx, [])
        committed = tx in self.committed
        attempted = tx in self.commit_attempted
        self.committed.discard(tx)
        self.commit_attempted.discard(tx)

        if committed:
            if tx.parent is not None and actions:
                self.entries.setdefault(tx.parent, []).extend(actions)
                return
            for action in actions:
                if action.commit is None:
                    continue
                try:
                    action.commit()
                except Exception as exc:
                    self.errors.append(type(exc).__name__)
                    logger.error(
                        "Transaction commit callback failed: %s",
                        type(exc).__name__,
                    )
            return

        if attempted:
            # The database may have committed even though the client saw an
            # error.  Never compensate a staged mutation in this state; release
            # only coordination locks so durable recovery can resolve the
            # staged work from the database marker.
            self.errors.append("AmbiguousCommit")
            for action in reversed(actions):
                if action.release is None:
                    continue
                try:
                    action.release()
                except Exception as exc:
                    self.errors.append(type(exc).__name__)
                    logger.error(
                        "Transaction release callback failed: %s",
                        type(exc).__name__,
                    )
            logger.error(
                "Transaction commit outcome is ambiguous; preserving staged mutations for recovery."
            )
            return

        for action in reversed(actions):
            try:
                action.undo()
            except Exception as exc:
                self.errors.append(type(exc).__name__)
                logger.error(
                    "Transaction compensation failed: %s",
                    type(exc).__name__,
                )


def get_transaction_journal(session):
    """Reuse one journal per session."""
    key = "aiol_transaction_compensation_journal"

    journal = session.info.get(key)

    if journal is None:
        journal = TransactionJournal(session)
        session.info[key] = journal

    return journal