import hashlib
import logging
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1 import support
from app.services import support_attachment_storage


@pytest.mark.parametrize('broker_error', [None, ConnectionError('broker unavailable')])
def test_channel_outbox_requests_one_dispatch(monkeypatch, broker_error):
    tasks = ModuleType('app.workers.tasks')
    dispatch = Mock(side_effect=broker_error, return_value=object())
    tasks.dispatch_support_channel_outbox = SimpleNamespace(delay=dispatch)
    monkeypatch.setitem(sys.modules, tasks.__name__, tasks)

    assert support._kick_channel_outbox() is None
    dispatch.assert_called_once_with()


@pytest.mark.parametrize('subject', ['   ', 'first\nsecond', 'first\rsecond'])
def test_ticket_rejects_blank_or_multiline_subject(subject):
    with pytest.raises(ValidationError) as error:
        support.TicketCreate(subject=subject, message='Please help.')

    issue, = error.value.errors()
    assert issue['loc'] == ('subject',)
    assert 'Ticket subjects must be a non-empty single line.' in issue['msg']


def test_ticket_rejects_whitespace_only_message():
    with pytest.raises(ValidationError) as error:
        support.TicketCreate(subject='Need help', message=' \n\t ')

    issue, = error.value.errors()
    assert issue['loc'] == ('message',)
    assert 'Ticket messages must contain non-whitespace text.' in issue['msg']


def test_ticket_trims_fields_and_preserves_internal_message_newlines():
    ticket = support.TicketCreate(subject='  Need help  ', message='  first\nsecond  ')

    assert ticket.subject == 'Need help'
    assert ticket.message == 'first\nsecond'


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        (' Text/Plain ; charset=UTF-8', 'text/plain'),
        ('application/vnd.example+json', 'application/vnd.example+json'),
        ('a' * 63 + '/' + 'b' * 127, 'a' * 63 + '/' + 'b' * 127),
        (None, 'application/octet-stream'),
        ('', 'application/octet-stream'),
        ('text', 'application/octet-stream'),
        ('text/plain\r\nX-Test: yes', 'application/octet-stream'),
        ('a' * 64 + '/plain', 'application/octet-stream'),
        ('text/' + 'b' * 128, 'application/octet-stream'),
    ],
)
def test_attachment_content_type_normalization(value, expected):
    assert support._safe_attachment_content_type(value) == expected


@pytest.fixture
def store(monkeypatch):
    storage = Mock(spec=['get', 'delete'])
    monkeypatch.setattr(support_attachment_storage, 'get_support_attachment_store', lambda: storage)
    return storage


@pytest.fixture
def attachment():
    payload = b'original bytes'
    item = SimpleNamespace(
        id=uuid4(),
        filename='résumé.txt',
        byte_size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    ticket = SimpleNamespace(organization_id=uuid4(), user_id=uuid4())
    return item, ticket, payload


def test_attachment_response_returns_verified_private_download(store, attachment):
    item, ticket, payload = attachment
    store.get.return_value = payload

    response = support._attachment_response(item, ticket)

    store.get.assert_called_once_with(
        organization_id=ticket.organization_id,
        owner_user_id=ticket.user_id,
        attachment_id=item.id,
    )
    assert response.status_code == 200
    assert response.body == payload
    assert response.headers['content-type'] == 'application/octet-stream'
    assert response.headers['content-length'] == str(len(payload))
    assert response.headers['content-disposition'] == (
        'attachment; filename="r_sum_.txt"; filename*=UTF-8\'\'r%C3%A9sum%C3%A9.txt'
    )
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.headers['etag'] == f'"{item.sha256}"'


@pytest.mark.parametrize('error_type', [FileNotFoundError, PermissionError, OSError, ValueError])
def test_attachment_response_reports_unavailable_storage(store, attachment, error_type):
    item, ticket, _ = attachment
    store.get.side_effect = error_type('storage detail')

    with pytest.raises(HTTPException) as error:
        support._attachment_response(item, ticket)

    assert error.value.status_code == 410
    assert error.value.detail == 'Support attachment file is unavailable.'


@pytest.mark.parametrize('stored_bytes', [b'', b'Original bytes'], ids=['wrong-size', 'wrong-digest'])
def test_attachment_response_rejects_corrupted_payload(store, attachment, stored_bytes):
    item, ticket, _ = attachment
    store.get.return_value = stored_bytes

    with pytest.raises(HTTPException) as error:
        support._attachment_response(item, ticket)

    assert error.value.status_code == 410
    assert error.value.detail == 'Support attachment file failed integrity verification.'


def test_remove_attachment_files_continues_after_oserror(store, caplog):
    organization_id, owner_id, first_id, second_id = (uuid4() for _ in range(4))
    failure = PermissionError('cannot delete first attachment')
    store.delete.side_effect = [failure, None]

    with caplog.at_level(logging.ERROR, logger=support.logger.name):
        support._remove_attachment_files(organization_id, owner_id, [first_id, second_id])

    assert store.delete.call_args_list == [
        call(organization_id=organization_id, owner_user_id=owner_id, attachment_id=first_id),
        call(organization_id=organization_id, owner_user_id=owner_id, attachment_id=second_id),
    ]
    records = [record for record in caplog.records if record.name == support.logger.name]
    record, = records
    assert record.getMessage() == 'Could not remove a private support attachment file.'
    assert record.exc_info[1] is failure
