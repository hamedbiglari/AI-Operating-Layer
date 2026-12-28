'''Regression tests for the owner-scoped account backup merge.'''

import hashlib
import json
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, MetaData, String, Table, Uuid, select

from app.ingestion import storage as source_storage
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.organization import Organization
from app.models.source import Source
from app.models.support_ticket import SupportTicketAttachment
from app.models.user import User
from app.services import account_backup_service as backup
from app.services import transactional_source_storage
from tests.test_account_backup_attachments_batch21 import (
    attachment_context,
    encode_archive,
    members_of,
)


def _new_account(db):
    key = uuid4().hex
    organization = Organization(name='Backup regression', slug=f'backup-{key}')
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email=f'{key}@example.test', name='Live owner')
    db.add(user)
    db.flush()
    return user


@pytest.fixture
def owner(db_session):
    return _new_account(db_session)


def _archive(owner, records, *, manifest_entries=None, files=None):
    manifest = {
        'format': 'AIOL-account-backup-v1',
        'user_id': str(owner.id),
        'organization_id': str(owner.organization_id),
    }
    manifest.update(manifest_entries or {})
    records = {
        'users': [{'id': owner.id, 'organization_id': owner.organization_id, 'name': 'Archived owner'}],
        'organizations': [{'id': owner.organization_id}],
        **records,
    }
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        archive.writestr('manifest.json', json.dumps(manifest))
        for name, rows in records.items():
            lines = (json.dumps(row, default=str) for row in rows)
            archive.writestr(f'records/{name}.jsonl', '\n \n' + '\n'.join(lines) + '\n')
        for path, data in (files or {}).items():
            archive.writestr(path, data)
    return output.getvalue()


def _source_row(owner, **overrides):
    return {
        'id': uuid4(),
        'organization_id': owner.organization_id,
        'owner_user_id': owner.id,
        'source_type': 'user_upload',
        'title': 'Archived source',
        **overrides,
    }


def _document_row(owner, source_id, **overrides):
    return {
        'id': uuid4(),
        'organization_id': owner.organization_id,
        'source_id': source_id,
        'title': 'Archived document',
        **overrides,
    }


def test_merge_keeps_live_identity_and_filters_foreign_and_dangling_sources(db_session, owner):
    good = _source_row(owner)
    foreign_org = _source_row(owner, organization_id=uuid4())
    foreign_user = _source_row(owner, owner_user_id=uuid4())
    dangling = _source_row(owner, full_text_document_id=uuid4())
    later = Source(**_source_row(owner, title='Created after backup'))
    db_session.add(later)
    db_session.flush()

    payload = _archive(owner, {'sources': [good, foreign_org, foreign_user, dangling]})
    summary = backup.restore_account_backup(db_session, owner, payload)

    assert summary['records_restored'] == 1
    assert summary['records_skipped'] == 5
    assert summary['billing_and_identity_restored'] is False
    assert db_session.get(User, owner.id).name == 'Live owner'
    assert db_session.get(Source, good['id']).title == 'Archived source'
    assert db_session.get(Source, later.id).title == 'Created after backup'
    for row in (foreign_org, foreign_user, dangling):
        assert db_session.get(Source, row['id']) is None


@pytest.mark.parametrize('row_limit', [None, 4], ids=['merge', 'over-limit'])
def test_removed_table_rows_count_toward_limit_but_are_not_imported(
    db_session, owner, monkeypatch, row_limit,
):
    source = _source_row(owner)
    orphan = _document_row(owner, uuid4())
    payload = _archive(owner, {
        'sources': [source],
        'documents': [orphan],
        'removed_backup_regression_table': [{'id': 'legacy'}],
    })

    if row_limit is None:
        result = backup.restore_account_backup(db_session, owner, payload)
        assert result['records_restored'] == 1
        assert result['records_skipped'] == 4
        assert result['tables_restored'] == 1
        assert db_session.get(Source, source['id']).title == source['title']
    else:
        monkeypatch.setattr(backup, '_MAX_RESTORE_ROWS', row_limit)
        with pytest.raises(backup.BackupRestoreError, match='too many database records'):
            backup.restore_account_backup(db_session, owner, payload)
        assert db_session.get(Source, source['id']) is None
    assert db_session.get(Document, orphan['id']) is None


@pytest.mark.parametrize('scope', ['organization', 'user', 'parent'])
def test_merge_refuses_to_reassign_existing_rows(db_session, owner, scope):
    if scope == 'organization':
        live_owner = _new_account(db_session)
    elif scope == 'user':
        live_owner = User(organization_id=owner.organization_id, email=f'{uuid4().hex}@example.test', name='Peer')
        db_session.add(live_owner)
        db_session.flush()
    else:
        live_owner = owner
    live_source = Source(**_source_row(live_owner, title='Live source'))
    db_session.add(live_source)
    db_session.flush()

    if scope == 'parent':
        live_document = Document(**_document_row(owner, live_source.id, title='Live document'))
        db_session.add(live_document)
        db_session.flush()
        new_source = _source_row(owner)
        records = {
            'sources': [new_source],
            'documents': [_document_row(owner, new_source['id'], id=live_document.id)],
        }
        message = 'conflicts with data outside this account'
    else:
        records = {'sources': [_source_row(owner, id=live_source.id)]}
        message = f'conflicts with another {scope}'

    with pytest.raises(backup.BackupRestoreError, match=message):
        backup.restore_account_backup(db_session, owner, _archive(owner, records))

    db_session.refresh(live_source)
    assert live_source.title == 'Live source'
    assert live_source.organization_id == live_owner.organization_id
    assert live_source.owner_user_id == live_owner.id
    if scope == 'parent':
        db_session.refresh(live_document)
        assert live_document.source_id == live_source.id
        assert live_document.title == 'Live document'
        assert db_session.get(Source, new_source['id']) is None


@pytest.mark.parametrize('second_file', ['missing', 'valid', 'orphaned'])
def test_attachment_merge_requires_bytes_and_an_accepted_parent(db_session, attachment_context, second_file):
    context = attachment_context
    members = members_of(context)
    manifest = json.loads(members['manifest.json'])
    original_file = manifest['support_attachment_files'][0]
    record_path = 'records/support_ticket_attachments.jsonl'
    rows = [json.loads(line) for line in members[record_path].splitlines() if line.strip()]
    original_row = next(row for row in rows if row['id'] == original_file['attachment_id'])
    second_id = uuid4()
    second_row = dict(original_row, id=str(second_id), filename='second.txt')
    if second_file == 'orphaned':
        second_row['ticket_id'] = str(uuid4())
    rows.append(second_row)
    members[record_path] = '\n'.join(json.dumps(row) for row in rows).encode()
    if second_file != 'missing':
        second_path = f'support_attachments/{second_id}.txt'
        manifest['support_attachment_files'].append(dict(
            original_file, attachment_id=str(second_id), archive_path=second_path,
            ticket_id=second_row['ticket_id'],
        ))
        members[second_path] = context['payload']
    members['manifest.json'] = json.dumps(manifest).encode()

    result = backup.restore_account_backup(db_session, context['owner'], encode_archive(members))

    assert result['support_attachments_restored'] == (2 if second_file == 'valid' else 1)
    store = context['store']
    assert store.get(**context['location']) == context['payload']
    second_location = dict(context['location'], attachment_id=second_id)
    second = db_session.get(SupportTicketAttachment, second_id)
    if second_file == 'valid':
        assert second is not None
        assert (second.ticket_id, second.message_id, second.filename) == (
            context['ticket'].id, context['message'].id, 'second.txt',
        )
        assert store.get(**second_location) == context['payload']
    else:
        assert second is None
        with pytest.raises(FileNotFoundError):
            store.get(**second_location)


@pytest.fixture
def original_archive(owner, monkeypatch, tmp_path):
    store = source_storage.OriginalSourceStore(tmp_path / 'sources')
    requests = []

    def get_store():
        requests.append(store)
        return store

    monkeypatch.setattr(source_storage, 'get_store', get_store)
    source = _source_row(owner)
    document = _document_row(owner, source['id'])
    conversions, entries, files = [], [], {}
    for label, is_current in [('current', True), ('historical', False)]:
        name = f'{label}.txt'
        payload = f'{label} original text'.encode()
        digest = hashlib.sha256(payload).hexdigest()
        conversion = {
            'id': uuid4(),
            'organization_id': owner.organization_id,
            'document_id': document['id'],
            'original_filename': name,
            'source_hash': digest,
            'source_size_bytes': len(payload),
            'converter_name': 'fixture',
            'converter_version': '1',
            'is_current': is_current,
        }
        path = f'originals/{label}.txt'
        conversions.append(conversion)
        entries.append({
            'archive_path': path,
            'conversion_id': str(conversion['id']),
            'document_id': str(document['id']),
            'original_filename': name,
            'sha256': digest,
            'size_bytes': len(payload),
        })
        files[path] = payload
    payload = _archive(
        owner,
        {'sources': [source], 'documents': [document], 'document_conversions': conversions},
        manifest_entries={'original_files': entries},
        files=files,
    )
    return SimpleNamespace(
        payload=payload, store=store, requests=requests, document_id=document['id'],
        conversion_ids=[row['id'] for row in conversions], entries=entries, files=files,
    )


def test_restore_two_originals_links_only_current_conversion_to_document(db_session, owner, original_archive):
    case = original_archive
    result = backup.restore_account_backup(db_session, owner, case.payload)

    assert result['original_files_restored'] == 2
    assert result['records_restored'] == 4
    assert case.requests == [case.store]
    document = db_session.get(Document, case.document_id)
    current, historical = [db_session.get(DocumentConversion, key) for key in case.conversion_ids]
    assert document.storage_path == current.storage_path
    assert historical.storage_path != current.storage_path
    for conversion, entry in zip((current, historical), case.entries):
        assert conversion.document_id == document.id
        assert conversion.source_hash == entry['sha256']
        assert case.store.get(
            organization_id=owner.organization_id, owner_user_id=owner.id,
            storage_path=conversion.storage_path,
        ) == case.files[entry['archive_path']]


@pytest.mark.parametrize('failure', ['size', 'storage_hash'])
def test_restore_rejects_unverifiable_original_before_import(db_session, owner, original_archive, monkeypatch, failure):
    case = original_archive
    if failure == 'size':
        monkeypatch.setattr(backup, '_MAX_RESTORE_FILE_BYTES', case.entries[0]['size_bytes'] - 1)
        expected = 'original file exceeds'
    else:
        def report_wrong_hash(store, *, organization_id, owner_user_id, data, filename, journal):
            assert store is case.store
            assert (organization_id, owner_user_id) == (owner.organization_id, owner.id)
            assert data == case.files[case.entries[0]['archive_path']]
            return source_storage.StoredObject('unused.txt', '0' * 64, len(data), False)

        monkeypatch.setattr(transactional_source_storage, 'restore_original_source_transactionally', report_wrong_hash)
        expected = 'failed storage verification'

    with pytest.raises(backup.BackupRestoreError, match=expected):
        backup.restore_account_backup(db_session, owner, case.payload)

    assert case.requests == ([] if failure == 'size' else [case.store])
    assert db_session.get(Document, case.document_id) is None
    assert all(db_session.get(DocumentConversion, key) is None for key in case.conversion_ids)


def _register_fixture_tables(monkeypatch, *tables):
    mapped = list(backup.Base.registry.mappers)
    mapped.extend(SimpleNamespace(local_table=table) for table in tables)
    monkeypatch.setattr(backup, 'Base', SimpleNamespace(registry=SimpleNamespace(mappers=mapped)))


@pytest.fixture
def cycle_tables(db_session, monkeypatch):
    def create(*, nullable_backlink):
        metadata = MetaData()
        a = Table(
            'restore_regression_a', metadata,
            Column('id', Uuid, primary_key=True),
            Column('user_id', Uuid, nullable=False),
            Column('peer_id', ForeignKey('restore_regression_b.id'), nullable=False),
            Column('parent_id', ForeignKey('restore_regression_a.id')),
            Column('required_self_id', ForeignKey('restore_regression_a.id'), nullable=False),
            prefixes=['TEMPORARY'],
        )
        b = Table(
            'restore_regression_b', metadata,
            Column('id', Uuid, primary_key=True),
            Column('user_id', Uuid, nullable=False),
            Column('backlink_id', ForeignKey(
                'restore_regression_a.id', name='fk_restore_regression_backlink', use_alter=True,
            ), nullable=nullable_backlink),
            prefixes=['TEMPORARY'],
        )
        marker = Table(
            'restore_regression_marker', metadata,
            Column('id', ForeignKey('restore_regression_a.id'), primary_key=True),
            prefixes=['TEMPORARY'],
        )
        metadata.create_all(db_session.connection(), checkfirst=False)
        _register_fixture_tables(monkeypatch, a, b, marker)
        return a, b, marker

    return create


def _cycle_records(owner, a, b, marker, *, nullable_backlink):
    first_a, second_a, first_b, second_b = [uuid4() for _ in range(4)]
    return {
        a.name: [
            {'id': first_a, 'user_id': owner.id, 'peer_id': first_b, 'parent_id': second_a, 'required_self_id': first_a},
            {'id': second_a, 'user_id': owner.id, 'peer_id': first_b, 'parent_id': None, 'required_self_id': second_a},
        ],
        b.name: [
            {'id': first_b, 'user_id': owner.id, 'backlink_id': first_a},
            {'id': second_b, 'user_id': owner.id, 'backlink_id': None if nullable_backlink else second_a},
        ],
        marker.name: [{'id': first_a}],
    }


def test_restore_relinks_nullable_cycles_and_replays_primary_key_only_rows(
    db_session, owner, cycle_tables,
):
    a, b, marker = cycle_tables(nullable_backlink=True)
    records = _cycle_records(owner, a, b, marker, nullable_backlink=True)
    payload = _archive(owner, records)

    for _ in range(2):
        result = backup.restore_account_backup(db_session, owner, payload)

        assert result['records_restored'] == 5
        assert result['records_skipped'] == 2
        assert result['tables_restored'] == 3
        assert set(db_session.execute(
            select(a.c.id, a.c.user_id, a.c.peer_id, a.c.parent_id, a.c.required_self_id)
        ).tuples()) == {
            (row['id'], owner.id, row['peer_id'], row['parent_id'], row['required_self_id'])
            for row in records[a.name]
        }
        assert set(db_session.execute(select(b.c.id, b.c.user_id, b.c.backlink_id)).tuples()) == {
            (row['id'], owner.id, row['backlink_id']) for row in records[b.name]
        }
        assert db_session.scalars(select(marker.c.id)).all() == [records[marker.name][0]['id']]


def test_restore_rejects_non_nullable_cycle_without_inserting_rows(db_session, owner, cycle_tables):
    a, b, marker = cycle_tables(nullable_backlink=False)
    payload = _archive(owner, _cycle_records(owner, a, b, marker, nullable_backlink=False))

    with pytest.raises(backup.BackupRestoreError, match='non-nullable foreign-key cycle'):
        backup.restore_account_backup(db_session, owner, payload)

    for table in (a, b, marker):
        assert db_session.execute(select(table)).all() == []


def test_restore_handles_composite_foreign_key_rows(db_session, owner, monkeypatch):
    metadata = MetaData()
    parent = Table(
        'restore_regression_composite_a', metadata,
        Column('id', Uuid, primary_key=True),
        Column('user_id', Uuid, primary_key=True),
        Column('title', String(255)),
        prefixes=['TEMPORARY'],
    )
    child = Table(
        'restore_regression_composite_b', metadata,
        Column('id', Uuid, primary_key=True),
        Column('user_id', Uuid, nullable=False),
        Column('parent_id', Uuid, nullable=False),
        Column('parent_user_id', Uuid, nullable=False),
        Column('title', String(255)),
        ForeignKeyConstraint(
            ['parent_id', 'parent_user_id'],
            ['restore_regression_composite_a.id', 'restore_regression_composite_a.user_id'],
            name='fk_restore_regression_composite',
        ),
        prefixes=['TEMPORARY'],
    )
    metadata.create_all(db_session.connection(), checkfirst=False)
    _register_fixture_tables(monkeypatch, parent, child)
    parent_id, child_id = uuid4(), uuid4()
    db_session.execute(parent.insert().values(
        id=parent_id, user_id=owner.id, title='Live parent',
    ))
    db_session.execute(child.insert().values(
        id=child_id, user_id=owner.id, parent_id=parent_id,
        parent_user_id=owner.id, title='Live child',
    ))
    payload = _archive(owner, {
        parent.name: [{'id': parent_id, 'user_id': owner.id, 'title': 'Archived parent'}],
        child.name: [{
            'id': child_id, 'user_id': owner.id, 'parent_id': parent_id,
            'parent_user_id': owner.id, 'title': 'Archived child',
        }],
    })

    result = backup.restore_account_backup(db_session, owner, payload)

    assert result['records_restored'] == 2
    assert result['records_skipped'] == 2
    assert db_session.execute(
        select(parent.c.id, parent.c.user_id, parent.c.title).where(parent.c.id == parent_id)
    ).one() == (parent_id, owner.id, 'Archived parent')
    assert db_session.execute(
        select(child.c.id, child.c.user_id, child.c.parent_id, child.c.parent_user_id, child.c.title)
        .where(child.c.id == child_id)
    ).one() == (child_id, owner.id, parent_id, owner.id, 'Archived child')


def test_merge_updates_same_account_duplicate_and_preserves_identity(db_session, owner):
    live = Source(**_source_row(owner, title='Live source'))
    db_session.add(live)
    db_session.flush()
    archived = _source_row(owner, id=live.id, title='Archived source')

    result = backup.restore_account_backup(db_session, owner, _archive(owner, {'sources': [archived]}))

    assert result['records_restored'] == 1
    assert result['records_skipped'] == 2
    db_session.refresh(live)
    assert live.title == 'Archived source'
    assert live.organization_id == owner.organization_id
    assert live.owner_user_id == owner.id


def test_restore_relinks_nullable_self_reference(db_session, owner, monkeypatch):
    metadata = MetaData()
    table = Table(
        'restore_regression_nullable_self', metadata,
        Column('id', Uuid, primary_key=True),
        Column('user_id', Uuid, nullable=False),
        Column('parent_id', ForeignKey('restore_regression_nullable_self.id'), nullable=True),
        prefixes=['TEMPORARY'],
    )
    metadata.create_all(db_session.connection(), checkfirst=False)
    _register_fixture_tables(monkeypatch, table)
    row_id = uuid4()
    payload = _archive(owner, {
        table.name: [{'id': row_id, 'user_id': owner.id, 'parent_id': row_id}],
    })

    result = backup.restore_account_backup(db_session, owner, payload)

    assert result['records_restored'] == 1
    assert result['records_skipped'] == 2
    assert db_session.execute(
        select(table.c.id, table.c.user_id, table.c.parent_id)
    ).one() == (row_id, owner.id, row_id)


def test_restore_rejects_pure_non_nullable_cycle(db_session, owner, monkeypatch):
    metadata = MetaData()
    a = Table(
        'restore_regression_pure_a', metadata,
        Column('id', Uuid, primary_key=True),
        Column('user_id', Uuid, nullable=False),
        Column('peer_id', ForeignKey('restore_regression_pure_b.id'), nullable=False),
        prefixes=['TEMPORARY'],
    )
    b = Table(
        'restore_regression_pure_b', metadata,
        Column('id', Uuid, primary_key=True),
        Column('user_id', Uuid, nullable=False),
        Column('backlink_id', ForeignKey(
            'restore_regression_pure_a.id', name='fk_restore_regression_pure_backlink', use_alter=True,
        ), nullable=False),
        prefixes=['TEMPORARY'],
    )
    metadata.create_all(db_session.connection(), checkfirst=False)
    _register_fixture_tables(monkeypatch, a, b)
    a_id, b_id = uuid4(), uuid4()
    payload = _archive(owner, {
        a.name: [{'id': a_id, 'user_id': owner.id, 'peer_id': b_id}],
        b.name: [{'id': b_id, 'user_id': owner.id, 'backlink_id': a_id}],
    })

    with pytest.raises(backup.BackupRestoreError, match='non-nullable foreign-key cycle'):
        backup.restore_account_backup(db_session, owner, payload)

    assert db_session.execute(select(a)).all() == []
    assert db_session.execute(select(b)).all() == []
