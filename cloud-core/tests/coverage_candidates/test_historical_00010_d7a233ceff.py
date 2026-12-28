"""Regression tests for the Telegram support webhook."""
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.support_channel import SupportChannelLink, SupportChannelLinkToken
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.services import support_attachment_storage
from app.services import support_channel_service as channels


ENDPOINT = '/api/v1/support/webhooks/telegram'
SECRET = 'test_webhook_secret_' + 's' * 24
SECRET_HEADER = 'X-Telegram-Bot-Api-Secret-Token'
CHAT_ID = '817250'
EVENT_AT = datetime(2025, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
DOCUMENT = {'document': {'file_id': 'fixture-file', 'file_name': 'example.txt'}}
LINK_HINT = 'create a fresh link'
FILE_HINT = 'Files must be 5 MiB or smaller'


def _unexpected_download(_message):
    pytest.fail('The webhook attempted an unexpected provider media download')


@pytest.fixture
def telegram(client, monkeypatch):
    for key, value in {
        'PUBLIC_BASE_URL': 'https://support.example.invalid',
        'TELEGRAM_BOT_TOKEN': 'synthetic-telegram-token',
        'TELEGRAM_BOT_USERNAME': 'fixture_support_bot',
        'TELEGRAM_WEBHOOK_SECRET': SECRET,
    }.items():
        monkeypatch.setattr(channels.settings, key, value)
    notices = []
    monkeypatch.setattr(channels, 'send_telegram_notice', lambda chat, text: notices.append((chat, text)))
    monkeypatch.setattr(channels, 'download_telegram_media', _unexpected_download)

    def post(**kwargs):
        kwargs.setdefault('headers', {SECRET_HEADER: SECRET})
        return client.post(ENDPOINT, **kwargs)

    return post, notices


def _update(**fields):
    return {'message': {
        'chat': {'id': int(CHAT_ID), 'type': 'private'},
        'from': {'id': 917250, 'first_name': 'Test', 'last_name': 'Customer'},
        **fields,
    }}


def _ok(response):
    assert response.status_code == 200, response.text
    assert response.json() == {'ok': True}


def _error(response, status, code, message):
    assert response.status_code == status, response.text
    body = response.json()
    assert body['error'] == {'code': code, 'message': message}
    assert body['request_id']


def _notice(notices, fragment):
    [(chat, text)] = notices
    assert chat == CHAT_ID
    assert fragment in text


def _links(db):
    return db.scalars(select(SupportChannelLink).where(
        SupportChannelLink.channel == 'telegram',
        SupportChannelLink.external_chat_id == CHAT_ID,
    )).all()


def _messages(db, provider_id):
    return db.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.provider == 'telegram',
        SupportTicketMessage.external_message_id == f'{CHAT_ID}:{provider_id}',
    )).all()


@pytest.fixture
def linked_account(db_session, register_org):
    account = register_org()
    row = SupportChannelLink(
        organization_id=UUID(account['organization']['id']),
        user_id=UUID(account['user']['id']),
        channel='telegram',
        external_chat_id=CHAT_ID,
        external_user_id='917250',
        linked_at=datetime.now(timezone.utc),
    )
    db_session.add(row)
    db_session.commit()
    return row


@pytest.fixture
def pairing_request(telegram, client, register_org, db_session):
    account = register_org()
    response = client.post('/api/v1/support/channels/telegram/link', headers=account['headers'])
    assert response.status_code == 201, response.text
    raw = parse_qs(urlsplit(response.json()['link_url']).query)['start'][0]
    user_id = UUID(account['user']['id'])
    token = db_session.scalars(select(SupportChannelLinkToken).where(
        SupportChannelLinkToken.channel == 'telegram',
        SupportChannelLinkToken.user_id == user_id,
    )).one()
    assert token.consumed_at is None
    return _update(message_id=3, text=f'/start@fixture_support_bot {raw}'), token


def test_telegram_configuration_and_update_validation(telegram, monkeypatch):
    post, notices = telegram
    with monkeypatch.context() as patch:
        patch.setattr(channels.settings, 'TELEGRAM_BOT_TOKEN', '')
        _error(post(content=b'{'), 503, 'HTTP_ERROR', 'Telegram support is not configured.')
    for headers in ({}, {SECRET_HEADER: 'incorrect'}):
        _error(post(content=b'{', headers=headers), 401, 'UNAUTHORIZED', 'Invalid Telegram webhook secret.')
    for payload in ({'content': b'{'}, {'json': []}):
        _error(post(**payload), 400, 'BAD_REQUEST', 'Invalid Telegram update.')
    assert notices == []


@pytest.mark.parametrize('update', [
    {'edited_message': {}},
    {'message': {'chat': {'id': 817250, 'type': 'group'}, 'message_id': 1, 'text': 'Help'}},
    _update(message_id=1),
    _update(text='Message without a provider ID'),
])
def test_telegram_ignores_non_actionable_updates(telegram, db_session, update):
    post, notices = telegram
    _ok(post(json=update))
    assert notices == []
    assert _messages(db_session, 1) == []
    assert _messages(db_session, '') == []
    assert _links(db_session) == []


@pytest.mark.parametrize(('fields', 'hint'), [
    ({'sticker': {'file_id': 'fixture-sticker'}}, 'attachment type is not supported'),
    ({'text': '/start'}, LINK_HINT),
    ({'text': '/start unknown-fixture-token'}, LINK_HINT),
    ({'text': 'Please help.'}, LINK_HINT),
    (DOCUMENT, LINK_HINT),
    ({'text': 'x' * 8001}, 'under 8,000 characters'),
])
def test_telegram_notifies_for_unlinked_or_unsupported_updates(telegram, db_session, fields, hint):
    post, notices = telegram
    _ok(post(json=_update(message_id=2, **fields)))
    _notice(notices, hint)
    assert _messages(db_session, 2) == []
    assert _links(db_session) == []


def test_telegram_pairs_once_when_start_update_is_replayed(telegram, pairing_request, db_session):
    post, notices = telegram
    update, token = pairing_request
    _ok(post(json=update))
    db_session.refresh(token)
    consumed_at = token.consumed_at
    assert consumed_at is not None
    [link] = _links(db_session)
    assert link.user_id == token.user_id
    assert link.organization_id == token.organization_id
    assert link.external_user_id == '917250'
    assert link.display_name == 'Test Customer'
    assert link.revoked_at is None
    _notice(notices, 'Your AIOL support account is connected')

    _ok(post(json=update))
    db_session.refresh(token)
    assert token.consumed_at == consumed_at
    assert [row.id for row in _links(db_session)] == [link.id]
    _notice(notices, 'Your AIOL support account is connected')
    assert _messages(db_session, 3) == []


def test_telegram_pairing_integrity_failure_rolls_back_token_and_link(
    telegram, pairing_request, db_session, monkeypatch,
):
    post, notices = telegram
    update, token = pairing_request
    audit_calls = []

    def fail_link_audit(_db, **kwargs):
        audit_calls.append(kwargs['action'])
        raise IntegrityError('link audit insert', {}, RuntimeError('simulated integrity conflict'))

    with monkeypatch.context() as patch:
        patch.setattr(channels, 'record_audit_log', fail_link_audit)
        _ok(post(json=update))
    assert audit_calls == ['support_channel.linked']
    _notice(notices, LINK_HINT)
    db_session.refresh(token)
    assert token.consumed_at is None
    assert _links(db_session) == []

    notices.clear()
    _ok(post(json=update))
    [link] = _links(db_session)
    assert link.user_id == token.user_id
    _notice(notices, 'Your AIOL support account is connected')


def test_telegram_duplicate_message_returns_before_downloading_media(
    telegram, linked_account, db_session,
):
    post, notices = telegram
    original = _update(message_id=10, date=int(EVENT_AT.timestamp()), text='Please help.')
    _ok(post(json=original))
    [message] = _messages(db_session, 10)
    assert message.body == 'Please help.'
    assert message.author_user_id == linked_account.user_id
    assert message.organization_id == linked_account.organization_id
    assert message.created_at == EVENT_AT
    original_id = message.id

    _ok(post(json=_update(message_id=10, caption='Replay with media', **DOCUMENT)))
    [message] = _messages(db_session, 10)
    assert message.id == original_id
    assert message.body == 'Please help.'
    assert notices == []


def test_telegram_media_rejections_and_provider_retry(telegram, linked_account, db_session, monkeypatch):
    post, notices = telegram
    event_timestamp = int(EVENT_AT.timestamp())

    def reject_media(_message):
        raise channels.ChannelDeliveryError('file exceeds provider limit', blocked=True)

    monkeypatch.setattr(channels, 'download_telegram_media', reject_media)
    _ok(post(json=_update(message_id=20, date=event_timestamp, **DOCUMENT)))
    _notice(notices, FILE_HINT)
    db_session.refresh(linked_account)
    assert linked_account.last_inbound_at == EVENT_AT
    assert _messages(db_session, 20) == []

    def unavailable_provider(_message):
        raise channels.ChannelDeliveryError('simulated provider timeout')

    notices.clear()
    monkeypatch.setattr(channels, 'download_telegram_media', unavailable_provider)
    _error(post(json=_update(message_id=21, date=event_timestamp + 60, **DOCUMENT)),
           503, 'HTTP_ERROR', 'Telegram media download is temporarily unavailable; retry the webhook.')
    db_session.refresh(linked_account)
    assert linked_account.last_inbound_at == EVENT_AT
    assert _messages(db_session, 21) == []
    assert notices == []


@pytest.mark.parametrize('invalid_data', [b'', b'x' * (channels.MAX_SUPPORT_ATTACHMENT_BYTES + 1)],
                         ids=['empty', 'oversized'])
def test_telegram_rejects_bad_downloaded_attachment(
    telegram, linked_account, db_session, monkeypatch, invalid_data,
):
    post, notices = telegram
    monkeypatch.setattr(channels, 'download_telegram_media', lambda _message: {
        'data': invalid_data, 'filename': 'example.txt', 'content_type': 'text/plain',
    })
    _ok(post(json=_update(message_id=30, **DOCUMENT)))
    _notice(notices, FILE_HINT)
    db_session.refresh(linked_account)
    assert linked_account.last_inbound_at is None
    assert _messages(db_session, 30) == []


@pytest.mark.parametrize('failure', [
    pytest.param(IntegrityError('attachment write', {}, RuntimeError('simulated conflict')), id='integrity'),
    pytest.param(channels.ChannelDeliveryError('simulated storage outage'), id='delivery'),
    pytest.param(RuntimeError('unexpected storage failure'), id='unexpected'),
])
def test_telegram_attachment_transaction_rolls_back(
    telegram, linked_account, db_session, monkeypatch, failure,
):
    post, notices = telegram
    data = b'fixture support attachment'
    monkeypatch.setattr(channels, 'download_telegram_media', lambda _message: {
        'data': data, 'filename': 'example.txt', 'content_type': 'text/plain',
    })
    storage_calls = []

    class FailingStore:
        def restore_transactionally(self, *, organization_id, owner_user_id, attachment_id, data, journal):
            storage_calls.append((organization_id, owner_user_id, attachment_id, data))
            raise failure

    monkeypatch.setattr(support_attachment_storage, 'get_support_attachment_store', FailingStore)
    request = _update(message_id=40, date=int(EVENT_AT.timestamp()), **DOCUMENT)
    if isinstance(failure, IntegrityError):
        _ok(post(json=request))
    elif isinstance(failure, channels.ChannelDeliveryError):
        _error(post(json=request), 503, 'HTTP_ERROR',
               'Private support attachment storage is temporarily unavailable; retry the webhook.')
    else:
        with pytest.raises(RuntimeError, match='unexpected storage failure'):
            post(json=request)

    [(organization_id, owner_user_id, attachment_id, attempted_data)] = storage_calls
    db_session.refresh(linked_account)
    assert organization_id == linked_account.organization_id
    assert owner_user_id == linked_account.user_id
    assert attempted_data == data
    assert linked_account.last_inbound_at is None
    assert _messages(db_session, 40) == []
    assert db_session.get(SupportTicketAttachment, attachment_id) is None
    assert db_session.scalars(select(SupportTicket).where(
        SupportTicket.channel_link_id == linked_account.id,
    )).all() == []
    assert notices == []
