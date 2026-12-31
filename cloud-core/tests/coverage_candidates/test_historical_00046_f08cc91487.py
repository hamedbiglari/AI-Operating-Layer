'''Regression tests for partial, owner-scoped account exports.'''

import hashlib
import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table

from app.db.base import Base
from app.ingestion import storage as original_storage
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.knowledge_object import KnowledgeObject
from app.models.organization import Organization
from app.models.source import Source
from app.models.support_ticket import (
    SupportTicket,
    SupportTicketAttachment,
    SupportTicketMessage,
)
from app.models.user import User
from app.services import knowledge_representation, support_attachment_storage
from app.services.account_backup_service import build_account_backup


USER_ID = UUID(int=101)
ORG_ID = UUID(int=102)


@pytest.fixture
def owner(db_session, register_org):
    account = register_org()
    return db_session.get(User, UUID(account['user']['id']))


def export_backup(db_session, owner):
    output = BytesIO()
    manifest = build_account_backup(db_session, owner, output)
    with ZipFile(output) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    assert json.loads(members['manifest.json']) == manifest
    assert manifest['user_id'] == str(owner.id)
    assert manifest['organization_id'] == str(owner.organization_id)
    return manifest, members


def rows(members, table):
    return [json.loads(line) for line in members[f'records/{table}.jsonl'].splitlines()]


@pytest.mark.parametrize('failure', ['wrong_size', 'wrong_digest', 'missing_bytes'])
def test_export_reports_unavailable_attachment_and_keeps_valid_bytes(
    db_session, owner, tmp_path, monkeypatch, failure,
):
    store = support_attachment_storage.SupportAttachmentStore(tmp_path / 'attachments')
    monkeypatch.setattr(support_attachment_storage, '_store', store)
    ticket = SupportTicket(
        organization_id=owner.organization_id,
        user_id=owner.id,
        subject='Attachment export regression',
        category='technical',
        priority='normal',
        status='open',
        language='en',
        last_message_at=datetime.now(timezone.utc),
    )
    db_session.add(ticket)
    db_session.flush()
    message = SupportTicketMessage(
        organization_id=owner.organization_id,
        ticket_id=ticket.id,
        author_user_id=owner.id,
        author_kind='user',
        source='dashboard',
        body='Two sent attachments.',
    )
    db_session.add(message)
    db_session.flush()

    expected = b'expected attachment bytes\x00'
    valid_bytes = b'valid independent attachment\x00'
    stored_bytes = {
        'wrong_size': expected + b'!',
        'wrong_digest': b'X' + expected[1:],
        'missing_bytes': None,
    }[failure]
    # The unavailable attachment sorts first, so the valid export also checks continuation.
    unavailable_id = UUID(int=1)
    valid_id = UUID(int=2)
    for attachment_id, filename, recorded, stored in (
        (unavailable_id, 'unavailable.bin', expected, stored_bytes),
        (valid_id, 'valid.bin', valid_bytes, valid_bytes),
    ):
        db_session.add(SupportTicketAttachment(
            id=attachment_id,
            organization_id=owner.organization_id,
            ticket_id=ticket.id,
            message_id=message.id,
            uploaded_by_user_id=owner.id,
            filename=filename,
            content_type='application/octet-stream',
            byte_size=len(recorded),
            sha256=hashlib.sha256(recorded).hexdigest(),
            expires_at=None,
        ))
        if stored is not None:
            store.put(
                organization_id=owner.organization_id,
                owner_user_id=owner.id,
                attachment_id=attachment_id,
                data=stored,
            )
    db_session.flush()

    manifest, members = export_backup(db_session, owner)

    assert manifest['support_attachments_unavailable'] == [
        {'attachment_id': str(unavailable_id), 'ticket_id': str(ticket.id)},
    ]
    path = f'support_attachments/{valid_id}.bin'
    assert manifest['support_attachment_files'] == [{
        'attachment_id': str(valid_id),
        'ticket_id': str(ticket.id),
        'message_id': str(message.id),
        'original_filename': 'valid.bin',
        'archive_path': path,
        'sha256': hashlib.sha256(valid_bytes).hexdigest(),
        'size_bytes': len(valid_bytes),
    }]
    assert {name for name in members if name.startswith('support_attachments/')} == {path}
    assert members[path] == valid_bytes
    assert {row['id'] for row in rows(members, 'support_ticket_attachments')} == {
        str(unavailable_id), str(valid_id),
    }


def test_export_distinguishes_absent_original_pointer_from_unreadable_original(
    db_session, owner, tmp_path, monkeypatch,
):
    store = original_storage.OriginalSourceStore(root=tmp_path / 'originals')
    monkeypatch.setattr(original_storage, '_store', store)
    source = Source(
        organization_id=owner.organization_id,
        owner_user_id=owner.id,
        source_type='user_upload',
        title='Original export regression',
    )
    db_session.add(source)
    db_session.flush()
    document = Document(
        organization_id=owner.organization_id,
        source_id=source.id,
        title='Conversion history',
    )
    db_session.add(document)
    db_session.flush()

    conversions = {}
    valid_bytes = b'original contents\x00\xff'
    for state, payload in (
        ('untracked', b'no stored path'),
        ('missing', b'file removed from storage'),
        ('available', valid_bytes),
    ):
        filename = f'{state}.txt'
        storage_path = None
        if state != 'untracked':
            stored = store.put(
                organization_id=owner.organization_id,
                owner_user_id=owner.id,
                data=payload,
                filename=filename,
            )
            storage_path = stored.storage_path
            if state == 'missing':
                Path(storage_path).unlink()
        conversion = DocumentConversion(
            organization_id=owner.organization_id,
            document_id=document.id,
            original_filename=filename,
            source_hash=hashlib.sha256(payload).hexdigest(),
            source_mime_type='text/plain',
            source_size_bytes=len(payload),
            storage_path=storage_path,
            converter_name='fixture-parser',
            converter_version='1',
            is_current=state == 'available',
        )
        conversions[state] = conversion
        db_session.add(conversion)
    db_session.flush()

    manifest, members = export_backup(db_session, owner)

    assert manifest['original_files_unavailable'] == [{
        'document_id': str(document.id),
        'conversion_id': str(conversions['missing'].id),
    }]
    available = conversions['available']
    path = f'originals/{document.id}/{available.id}-{available.source_hash}'
    assert manifest['original_files'] == [{
        'document_id': str(document.id),
        'source_id': str(source.id),
        'conversion_id': str(available.id),
        'original_filename': 'available.txt',
        'archive_path': path,
        'sha256': hashlib.sha256(valid_bytes).hexdigest(),
        'size_bytes': len(valid_bytes),
        'mime_type': 'text/plain',
    }]
    assert {name for name in members if name.startswith('originals/')} == {path}
    assert members[path] == valid_bytes
    conversion_rows = rows(members, 'document_conversions')
    assert {row['id'] for row in conversion_rows} == {
        str(conversion.id) for conversion in conversions.values()
    }
    assert all('storage_path' not in row for row in conversion_rows)


def test_export_keeps_knowledge_record_when_representations_are_unavailable(
    db_session, owner, monkeypatch,
):
    available = KnowledgeObject(
        organization_id=owner.organization_id,
        owner_user_id=owner.id,
        canonical_name='Available topic',
        slug='available-topic',
        object_type='topic',
    )
    unavailable = KnowledgeObject(
        organization_id=owner.organization_id,
        owner_user_id=owner.id,
        canonical_name='Unavailable topic',
        slug='unavailable-topic',
        object_type='topic',
    )
    db_session.add_all([available, unavailable])
    db_session.flush()

    # Simulate one record disappearing from the renderer's read view after discovery.
    load = knowledge_representation._load
    absent_id = uuid4()

    def load_with_one_missing(db, *, knowledge_object_id, organization_id):
        if knowledge_object_id == unavailable.id:
            knowledge_object_id = absent_id
        return load(
            db,
            knowledge_object_id=knowledge_object_id,
            organization_id=organization_id,
        )

    monkeypatch.setattr(knowledge_representation, '_load', load_with_one_missing)

    manifest, members = export_backup(db_session, owner)

    assert manifest['tables']['knowledge_objects'] == 2
    assert {row['id']: row['canonical_name'] for row in rows(members, 'knowledge_objects')} == {
        str(available.id): available.canonical_name,
        str(unavailable.id): unavailable.canonical_name,
    }
    prefix = f'knowledge/{available.id}'
    assert {name for name in members if name.startswith('knowledge/')} == {
        f'{prefix}.md', f'{prefix}.json', f'{prefix}.jsonld',
    }
    assert members[f'{prefix}.md'].decode('utf-8').splitlines()[0] == '# Available topic'
    assert json.loads(members[f'{prefix}.json'])['canonical_name'] == available.canonical_name
    assert json.loads(members[f'{prefix}.jsonld'])['@id'] == f'urn:aiol:knowledge:{available.id}'


class _FakeMappings:
    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)

    def one(self):
        if len(self._rows) != 1:
            raise AssertionError('expected exactly one row')
        return self._rows[0]


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return _FakeMappings(self._rows)

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, rows_by_table):
        self._rows_by_table = rows_by_table

    @staticmethod
    def _table_name(statement):
        froms = statement.get_final_froms()
        if len(froms) == 1:
            return getattr(froms[0], 'name', None)
        return None

    def execute(self, statement):
        return _FakeResult(self._rows_by_table.get(self._table_name(statement), []))

    def scalars(self, statement):
        return _FakeResult([])


def _row_for(table, **overrides):
    row = {column.name: None for column in table.columns}
    row.update(overrides)
    return row


def test_export_walks_metadata_without_pulling_unowned_tables(monkeypatch):
    metadata = MetaData()
    null_parents = Table(
        'null_parents', metadata,
        Column('id', Integer, primary_key=True),
        Column('user_id', String, nullable=False),
        Column('code', String, nullable=True, unique=True),
    )
    null_children = Table(
        'null_children', metadata,
        Column('id', Integer, primary_key=True),
        Column('user_id', String, nullable=False),
        Column('parent_code', String, ForeignKey('null_parents.code')),
    )
    valid_parents = Table(
        'valid_parents', metadata,
        Column('id', Integer, primary_key=True),
        Column('user_id', String, nullable=False),
        Column('code', String, nullable=False, unique=True),
    )
    valid_children = Table(
        'valid_children', metadata,
        Column('id', Integer, primary_key=True),
        Column('user_id', String, nullable=False),
        Column('parent_code', String, ForeignKey('valid_parents.code')),
    )
    fake_registry = SimpleNamespace(mappers=[
        SimpleNamespace(local_table=User.__table__),
        SimpleNamespace(local_table=Organization.__table__),
        SimpleNamespace(local_table=null_parents),
        SimpleNamespace(local_table=null_children),
        SimpleNamespace(local_table=valid_parents),
        SimpleNamespace(local_table=valid_children),
    ])
    monkeypatch.setattr(Base, 'registry', fake_registry)

    user = SimpleNamespace(id=USER_ID, organization_id=ORG_ID)
    rows_by_table = {
        'users': [_row_for(User.__table__, id=USER_ID, organization_id=ORG_ID)],
        'organizations': [_row_for(Organization.__table__, id=ORG_ID)],
        'null_parents': [_row_for(null_parents, id=1, user_id=USER_ID, code=None)],
        'valid_parents': [_row_for(valid_parents, id=2, user_id=USER_ID, code='keep')],
        'valid_children': [_row_for(valid_children, id=3, user_id=USER_ID, parent_code='keep')],
    }

    output = BytesIO()
    manifest = build_account_backup(_FakeSession(rows_by_table), user, output)

    assert manifest['tables'] == {
        'organizations': 1,
        'null_parents': 1,
        'users': 1,
        'valid_children': 1,
        'valid_parents': 1,
    }
    assert 'null_children' not in manifest['tables']
    with ZipFile(output) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    assert json.loads(members['manifest.json']) == manifest
