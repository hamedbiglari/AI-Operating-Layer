"""Transaction journal regression tests using PostgreSQL."""

import os

import tempfile

from pathlib import Path

import pytest

from sqlalchemy import text

from sqlalchemy.orm import Session

from app.db.session import engine

from app.services.transaction_journal import (

    TransactionJournal as Journal,

    get_transaction_journal,

)

def check_group_1(case):
    effects = []
    with Session(engine) as session:
        journal = Journal(session)
        session.execute(text('SELECT 1'))

        def add(name):
            effects.append(name)
            journal.register(lambda: effects.remove(name))
        if case == 'root_commit':
            add('root')
            session.commit()
            expected = ['root']
        elif case == 'root_rollback':
            add('root')
            session.rollback()
            expected = []
        elif case == 'session_close':
            add('root')
            session.close()
            expected = []
        elif case == 'nested_rollback':
            add('root')
            nested = session.begin_nested()
            add('nested')
            nested.rollback()
            assert effects == ['root']
            session.commit()
            expected = ['root']
        elif case == 'nested_commit_root_rollback':
            add('root')
            nested = session.begin_nested()
            add('nested')
            nested.commit()
            assert effects == ['root', 'nested']
            session.rollback()
            expected = []
        elif case == 'nested_commit_root_commit':
            add('root')
            nested = session.begin_nested()
            add('nested')
            nested.commit()
            session.commit()
            expected = ['root', 'nested']
        elif case == 'multiple_nested_transactions':
            add('root')
            first = session.begin_nested()
            add('first')
            second = session.begin_nested()
            add('second')
            second.commit()
            first.rollback()
            session.commit()
            expected = ['root']
        elif case == 'session_reuse':
            add('committed')
            session.commit()
            session.execute(text('SELECT 1'))
            add('rolled_back')
            session.rollback()
            expected = ['committed']
        elif case == 'cleanup_failure':
            add('root')

            def fail():
                raise OSError('Synthetic cleanup failure')
            journal.register(fail)
            session.rollback()
            assert journal.errors == ['OSError']
            expected = []
        elif case == 'rollback_order':
            order = []
            journal.register(lambda: order.append(1))
            journal.register(lambda: order.append(2))
            journal.register(lambda: order.append(3))
            session.rollback()
            assert order == [3, 2, 1]
            expected = []
        else:
            raise AssertionError(case)
        assert effects == expected, (case, effects, expected)
        assert not journal.entries, case
        assert not journal.committed, case
        if case != 'cleanup_failure':
            assert not journal.errors, case

@pytest.mark.parametrize('case', ['root_commit', 'root_rollback', 'session_close', 'nested_rollback', 'nested_commit_root_rollback', 'nested_commit_root_commit', 'multiple_nested_transactions', 'session_reuse', 'cleanup_failure', 'rollback_order'])
def test_transaction_group_1(case):
    check_group_1(case)

def create_new_file(path, payload, journal):
    try:
        handle = path.open('xb')
    except FileExistsError:
        if path.read_bytes() != payload:
            raise ValueError('Existing file differs')
        return False
    with handle:
        identity = os.fstat(handle.fileno())

        def undo():
            try:
                current = path.lstat()
            except FileNotFoundError:
                return
            if current.st_dev != identity.st_dev or current.st_ino != identity.st_ino:
                raise RuntimeError('File identity changed')
            if path.is_symlink():
                raise RuntimeError('Unexpected symbolic link')
            if path.read_bytes() != payload:
                raise RuntimeError('File contents changed')
            path.unlink()
        journal.register(undo)
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    return True

def check_group_2(case):
    with tempfile.TemporaryDirectory(prefix='aiol-transaction-probe-') as directory:
        folder = Path(directory)
        path = folder / 'attachment.bin'
        payload = b'synthetic-private-attachment'
        with Session(engine) as db:
            journal = Journal(db)
            db.execute(text('SELECT 1'))
            if case == 'new_file_commit':
                assert create_new_file(path, payload, journal)
                db.commit()
                assert path.read_bytes() == payload
            elif case == 'new_file_rollback':
                assert create_new_file(path, payload, journal)
                db.rollback()
                assert not path.exists()
            elif case == 'existing_file_rollback':
                path.write_bytes(payload)
                assert not create_new_file(path, payload, journal)
                db.rollback()
                assert path.read_bytes() == payload
            elif case == 'existing_conflicting_file':
                path.write_bytes(b'existing-private-data')
                try:
                    create_new_file(path, payload, journal)
                except ValueError:
                    pass
                else:
                    raise AssertionError('Conflicting file was accepted')
                db.rollback()
                assert path.read_bytes() == b'existing-private-data'
            elif case == 'nested_rollback':
                nested = db.begin_nested()
                create_new_file(path, payload, journal)
                nested.rollback()
                assert not path.exists()
                db.commit()
            elif case == 'nested_commit_outer_rollback':
                nested = db.begin_nested()
                create_new_file(path, payload, journal)
                nested.commit()
                assert path.exists()
                db.rollback()
                assert not path.exists()
            elif case == 'session_close':
                create_new_file(path, payload, journal)
                db.close()
                assert not path.exists()
            elif case == 'replacement_preserved':
                create_new_file(path, payload, journal)
                replacement = folder / 'replacement.bin'
                replacement.write_bytes(b'independent-replacement')
                replacement.replace(path)
                db.rollback()
                assert path.read_bytes() == b'independent-replacement'
                assert journal.errors == ['RuntimeError']
            elif case == 'modified_file_preserved':
                create_new_file(path, payload, journal)
                path.write_bytes(b'modified-content')
                db.rollback()
                assert path.read_bytes() == b'modified-content'
                assert journal.errors == ['RuntimeError']
            elif case == 'symlink_target_preserved':
                create_new_file(path, payload, journal)
                sentinel = folder / 'sentinel.bin'
                sentinel.write_bytes(b'protected-content')
                path.unlink()
                path.symlink_to(sentinel)
                db.rollback()
                assert path.is_symlink()
                assert sentinel.read_bytes() == b'protected-content'
                assert journal.errors == ['RuntimeError']
            elif case == 'database_flush_failure':
                create_new_file(path, payload, journal)
                try:
                    db.execute(text('SELECT 1 / 0'))
                except Exception:
                    db.rollback()
                else:
                    raise AssertionError('Database failure was not raised')
                assert not path.exists()
            elif case == 'multiple_files_rollback':
                second = folder / 'second.bin'
                create_new_file(path, payload, journal)
                create_new_file(second, b'second', journal)
                db.rollback()
                assert not path.exists()
                assert not second.exists()
            else:
                raise AssertionError(case)
            assert not journal.entries
            assert not journal.committed
            if case not in {'replacement_preserved', 'modified_file_preserved', 'symlink_target_preserved'}:
                assert not journal.errors

@pytest.mark.parametrize('case', ['new_file_commit', 'new_file_rollback', 'existing_file_rollback', 'existing_conflicting_file', 'nested_rollback', 'nested_commit_outer_rollback', 'session_close', 'replacement_preserved', 'modified_file_preserved', 'symlink_target_preserved', 'database_flush_failure', 'multiple_files_rollback'])
def test_transaction_group_2(case):
    check_group_2(case)


def test_single_journal_per_session():
    with Session(engine) as db:
        first = get_transaction_journal(db)
        second = get_transaction_journal(db)

        assert first is second

        db.execute(text("SELECT 1"))
        effects = ["new"]
        first.register(lambda: effects.remove("new"))

        db.rollback()
        assert effects == []
        assert not first.entries
        assert not first.errors


def test_registration_requires_active_transaction():
    with Session(engine) as db:
        journal = get_transaction_journal(db)

        with pytest.raises(
            RuntimeError, match="Active transaction required"
        ):
            journal.register(lambda: None)
