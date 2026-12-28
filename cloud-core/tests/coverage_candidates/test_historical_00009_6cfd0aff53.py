import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DataError
from sqlalchemy.orm.attributes import set_committed_value

from app.models.audit_log import AuditLog
from app.models.support_channel import SupportChannelLink, SupportChannelLinkToken, SupportChannelOutbox
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.services import support_attachment_storage as storage
from app.services import support_channel_service as channels


def utcnow():
    return datetime.now(timezone.utc)


@pytest.fixture
def owner(db_session, register_org):
    return db_session.get(User, UUID(register_org()['user']['id']))


@pytest.fixture
def store(tmp_path, monkeypatch):
    local_store = storage.SupportAttachmentStore(tmp_path / 'support')
    monkeypatch.setattr(storage, '_store', local_store)
    return local_store


@pytest.fixture
def telegram(monkeypatch):
    calls = []

    def send(chat_id, text):
        calls.append(('text', chat_id, text))
        return 'text-id'

    def send_document(chat_id, attachment):
        calls.append(('document', chat_id, attachment))
        return f'file-{len(calls)}'

    monkeypatch.setattr(channels, '_telegram_send', send)
    monkeypatch.setattr(channels, '_telegram_send_document', send_document)
    return calls


def add_link(db, owner, channel='telegram'):
    link = SupportChannelLink(
        organization_id=owner.organization_id, user_id=owner.id, channel=channel,
        external_chat_id=uuid4().hex, linked_at=utcnow(),
    )
    db.add(link)
    db.flush()
    return link


@pytest.fixture
def reply(db_session, owner):
    db = db_session
    link = add_link(db, owner)
    ticket = SupportTicket(
        organization_id=owner.organization_id, user_id=owner.id, subject='Support reply',
        status='waiting_on_user', last_message_at=utcnow(),
        channel_link_id=link.id, channel_provider=link.channel,
    )
    db.add(ticket)
    db.flush()
    message = SupportTicketMessage(
        organization_id=owner.organization_id, ticket_id=ticket.id,
        author_kind='platform_admin', source='dashboard', body='Here is your reply.',
    )
    db.add(message)
    db.flush()
    row = SupportChannelOutbox(
        organization_id=owner.organization_id, message_id=message.id, link_id=link.id,
        provider=link.channel, status='pending', attempts=0,
        next_attempt_at=utcnow() - timedelta(minutes=1),
    )
    db.add(row)
    db.commit()
    return link, ticket, message, row


def add_attachment(db, ticket, message, filename, data):
    item = SupportTicketAttachment(
        organization_id=ticket.organization_id, ticket_id=ticket.id, message_id=message.id,
        filename=filename, content_type='text/plain; charset=utf-8', byte_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    db.add(item)
    db.flush()
    return item


def outbox_counts(attempted=0, sent=0, failed=0, blocked=0):
    return dict(attempted=attempted, sent=sent, failed=failed, blocked=blocked)


@pytest.mark.parametrize('case', ['five', 'six', 'missing', 'wrong_hash', 'wrong_length'])
def test_outbox_attachment_limit_and_integrity(db_session, reply, store, telegram, case):
    db = db_session
    link, ticket, message, row = reply
    payload = b'private'
    count = {'five': 5, 'six': 6}.get(case, 1)
    for number in range(count):
        item = add_attachment(db, ticket, message, f'../evidence-{number}.txt', payload)
        if case in {'six', 'missing'}:
            continue
        stored = {'wrong_hash': b'changed', 'wrong_length': b'short'}.get(case, payload)
        store.put(
            organization_id=ticket.organization_id, owner_user_id=ticket.user_id,
            attachment_id=item.id, data=stored,
        )
    db.commit()

    result = channels.process_outbox(db, limit=1)
    db.refresh(row)
    db.refresh(link)
    db.refresh(message)
    assert row.locked_until is None
    assert row.next_attempt_at is None
    if case == 'five':
        assert result == outbox_counts(attempted=1, sent=1)
        assert row.status == 'sent'
        assert row.attempts == 1
        assert row.last_error is None
        assert row.sent_at is not None
        assert link.last_outbound_at == row.sent_at
        assert message.provider == 'telegram'
        assert row.provider_message_ids == ['text-id', 'file-2', 'file-3', 'file-4', 'file-5', 'file-6']
        assert telegram[0] == ('text', link.external_chat_id, message.body)
        documents = telegram[1:]
        assert len(documents) == 5
        assert {file['filename'] for _, _, file in documents} == {f'evidence-{n}.txt' for n in range(5)}
        for kind, chat_id, file in documents:
            assert (kind, chat_id) == ('document', link.external_chat_id)
            assert file['content_type'] == 'text/plain'
            assert file['data'] == payload
    else:
        expected_error = {
            'six': 'A channel reply may include at most five attachments.',
            'missing': 'A support attachment is unavailable.',
            'wrong_hash': 'A support attachment failed integrity verification.',
            'wrong_length': 'A support attachment failed integrity verification.',
        }[case]
        assert result == outbox_counts(attempted=int(case != 'six'), blocked=1)
        assert row.status == 'blocked'
        assert row.attempts == 1
        assert row.last_error == expected_error
        assert row.sent_at is None and link.last_outbound_at is None
        assert message.provider is None and row.provider_message_ids == []
        assert telegram == []


def test_outbox_sanitizes_unexpected_error_and_retries_when_due(db_session, reply, telegram, monkeypatch):
    db = db_session
    link, _, message, row = reply

    def fail(chat_id, text):
        assert (chat_id, text) == (link.external_chat_id, message.body)
        raise OSError('fixture-only sensitive provider details')

    with monkeypatch.context() as patch:
        patch.setattr(channels, '_telegram_send', fail)
        before = utcnow()
        assert channels.process_outbox(db, limit=0) == outbox_counts(attempted=1, failed=1)
        after = utcnow()
    db.refresh(row)
    assert row.status == 'pending' and row.attempts == 1
    assert row.last_error == 'Unexpected delivery failure (OSError).'
    assert row.sent_at is None and row.locked_until is None
    assert before + timedelta(minutes=1) <= row.next_attempt_at <= after + timedelta(minutes=1)
    assert channels.process_outbox(db, limit=1) == outbox_counts()
    assert telegram == []

    row.next_attempt_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1, sent=1)
    db.refresh(row)
    assert row.status == 'sent' and row.attempts == 2
    assert row.last_error is None and row.next_attempt_at is None
    assert row.provider_message_ids == ['text-id']
    assert telegram == [('text', link.external_chat_id, message.body)]
    assert channels.process_outbox(db, limit=1) == outbox_counts()


def test_outbox_reclaims_expired_lease_and_exhausts_retry_budget(db_session, reply, telegram, monkeypatch):
    db = db_session
    _, _, _, row = reply
    row.status = 'sending'
    row.attempts = channels.OUTBOX_MAX_ATTEMPTS - 1
    row.locked_until = utcnow() + timedelta(minutes=5)
    db.commit()
    assert channels.process_outbox(db, limit=1) == outbox_counts()
    assert telegram == []

    def unavailable(chat_id, text):
        raise channels.ChannelDeliveryError('upstream unavailable')

    row.locked_until = utcnow() - timedelta(seconds=1)
    db.commit()
    monkeypatch.setattr(channels, '_telegram_send', unavailable)
    assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1, failed=1)
    db.refresh(row)
    assert row.status == 'failed' and row.attempts == channels.OUTBOX_MAX_ATTEMPTS
    assert row.last_error == 'upstream unavailable'
    assert row.locked_until is None and row.next_attempt_at is None and row.sent_at is None


@pytest.mark.parametrize('change', ['revoke_link', 'release_claim'])
def test_outbox_rechecks_durable_state_after_reading_attachment(db_session, reply, store, telegram, monkeypatch, change):
    db = db_session
    link, ticket, message, row = reply
    data = b'private evidence'
    item = add_attachment(db, ticket, message, 'evidence.txt', data)
    owner_scope = dict(organization_id=ticket.organization_id, owner_user_id=ticket.user_id, attachment_id=item.id)
    store.put(**owner_scope, data=data)
    db.commit()
    read_file = store.get
    reads = []

    def read_then_change(**scope):
        payload = read_file(**scope)
        reads.append(scope)
        db.refresh(row)
        assert row.status == 'sending' and row.attempts == 1
        assert row.locked_until is not None
        if change == 'revoke_link':
            link.revoked_at = utcnow()
        else:
            row.status = 'failed'
            row.locked_until = None
            row.last_error = 'Claim released by another operation.'
        db.commit()
        return payload

    monkeypatch.setattr(store, 'get', read_then_change)
    assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1, blocked=1)
    db.refresh(row)
    db.refresh(message)
    assert reads == [owner_scope]
    assert telegram == []
    assert row.locked_until is None and row.next_attempt_at is None
    assert row.sent_at is None and message.provider is None
    if change == 'revoke_link':
        assert row.status == 'blocked'
        assert row.last_error == 'The support conversation or channel link changed before delivery.'
    else:
        assert row.status == 'failed'
        assert row.last_error == 'Claim released by another operation.'


def test_outbox_does_not_finalize_a_row_deleted_during_provider_call(db_session, reply, telegram, monkeypatch):
    db = db_session
    link, _, message, row = reply
    row_id = row.id

    def send_then_delete(chat_id, text):
        telegram.append((chat_id, text))
        db.refresh(row)
        assert row.status == 'sending'
        db.delete(row)
        db.commit()
        return 'accepted-by-provider'

    monkeypatch.setattr(channels, '_telegram_send', send_then_delete)
    assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1)
    assert telegram == [(link.external_chat_id, message.body)]
    assert db.get(SupportChannelOutbox, row_id) is None
    db.refresh(message)
    db.refresh(link)
    assert message.provider is None and link.last_outbound_at is None


@pytest.mark.parametrize(('missing', 'attempts', 'error'), [
    ('link', 0, 'The support channel or conversation message no longer exists.'),
    ('message', 0, 'The support channel or conversation message no longer exists.'),
    ('ticket', 1, 'The support ticket owner could not be verified.'),
])
def test_outbox_blocks_when_required_record_is_unavailable(db_session, reply, telegram, monkeypatch, missing, attempts, error):
    db = db_session
    link, ticket, message, row = reply
    row.locked_until = utcnow() - timedelta(seconds=1)
    db.commit()
    # The foreign keys prevent committing an orphan outbox row. Inject a read miss.
    absent = {
        'link': (SupportChannelLink, link.id),
        'message': (SupportTicketMessage, message.id),
        'ticket': (SupportTicket, ticket.id),
    }[missing]
    get = db.get
    before = utcnow()

    def get_with_missing_record(model, ident, *args, **kwargs):
        if (model, ident) == absent:
            return None
        return get(model, ident, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(db, 'get', get_with_missing_record)
        assert channels.process_outbox(db, limit=1) == outbox_counts(blocked=1)

    db.refresh(row)
    db.refresh(link)
    db.refresh(message)
    assert (row.status, row.attempts, row.last_error) == ('blocked', attempts, error)
    if attempts:
        assert before <= row.last_attempt_at <= utcnow()
    else:
        assert row.last_attempt_at is None
    assert row.next_attempt_at is None and row.locked_until is None
    assert row.sent_at is None and row.provider_message_ids == []
    assert message.provider is None and link.last_outbound_at is None
    assert telegram == []
    assert channels.process_outbox(db, limit=1) == outbox_counts()


def test_outbox_blocks_invalid_attachment_identifier_before_storage_read(db_session, reply, store, telegram, monkeypatch):
    db = db_session
    link, ticket, message, row = reply
    item = add_attachment(db, ticket, message, 'evidence.txt', b'private')
    db.commit()
    attachment_id = item.id
    assert list(message.attachments) == [item]
    reads = []
    read_file = store.get

    def track_read(**scope):
        reads.append(scope)
        return read_file(**scope)

    monkeypatch.setattr(store, 'get', track_read)
    # Simulate a malformed loaded value without updating the UUID primary key.
    set_committed_value(item, 'id', 'invalid-attachment-id')
    try:
        assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1, blocked=1)
    finally:
        set_committed_value(item, 'id', attachment_id)

    db.refresh(row)
    db.refresh(link)
    db.refresh(message)
    assert (row.status, row.attempts) == ('blocked', 1)
    assert row.last_error == 'The support attachment identifier is invalid.'
    assert row.locked_until is None and row.next_attempt_at is None
    assert row.sent_at is None and row.provider_message_ids == []
    assert message.provider is None and link.last_outbound_at is None
    assert reads == [] and telegram == []


@pytest.mark.parametrize('missing', ['message', 'link'])
def test_outbox_persists_provider_acceptance_when_metadata_lookup_misses(db_session, reply, telegram, monkeypatch, missing):
    db = db_session
    link, _, message, row = reply
    absent = {'message': (SupportTicketMessage, message.id), 'link': (SupportChannelLink, link.id)}[missing]
    get = db.get
    send = channels._telegram_send
    missed = []

    def get_after_provider_acceptance(model, ident, *args, **kwargs):
        if telegram and (model, ident) == absent:
            missed.append((model, ident))
            return None
        return get(model, ident, *args, **kwargs)

    with monkeypatch.context() as patch:
        # Keep the pre-send lookups real. A committed deletion would cascade to the outbox.
        patch.setattr(db, 'get', get_after_provider_acceptance)
        assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1, sent=1)

    db.refresh(row)
    db.refresh(link)
    db.refresh(message)
    assert missed == [absent]
    assert telegram == [('text', link.external_chat_id, message.body)]
    assert (row.status, row.attempts, row.provider_message_ids) == ('sent', 1, ['text-id'])
    assert row.sent_at is not None and row.last_error is None
    assert row.locked_until is None and row.next_attempt_at is None
    assert message.provider == (None if missing == 'message' else 'telegram')
    assert link.last_outbound_at == (None if missing == 'link' else row.sent_at)


def test_revoked_link_blocks_delivery_and_retry_resets_state(db_session, owner, reply, telegram):
    db = db_session
    link, _, _, row = reply
    link.revoked_at = utcnow()
    db.commit()
    assert channels.process_outbox(db, limit=1) == outbox_counts(attempted=1, blocked=1)
    db.refresh(row)
    assert row.status == 'blocked' and row.attempts == 1
    assert row.last_error == 'The user disconnected this channel.'
    assert row.next_attempt_at is None and row.locked_until is None
    assert telegram == []
    assert channels.retry_outbox(db, outbox_id=row.id, admin=owner).status == 'pending'
    db.refresh(row)
    assert row.attempts == 0 and row.last_error is None


@pytest.mark.parametrize('status', ['failed', 'blocked'])
def test_retry_outbox_resets_delivery_fields_and_audits_once(db_session, owner, reply, status):
    db = db_session
    _, ticket, _, row = reply
    row.status = status
    row.attempts = 5
    row.last_error = 'Previous failure'
    row.locked_until = utcnow() + timedelta(minutes=1)
    row.last_attempt_at = utcnow() - timedelta(minutes=1)
    previous_attempt = row.last_attempt_at
    db.commit()
    before = utcnow()
    updated = channels.retry_outbox(db, outbox_id=row.id, admin=owner)
    assert updated.id == row.id
    db.refresh(row)
    assert row.status == 'pending' and row.attempts == 0
    assert row.last_error is None and row.locked_until is None
    assert before <= row.next_attempt_at <= utcnow()
    assert row.last_attempt_at == previous_attempt
    assert channels.retry_outbox(db, outbox_id=row.id, admin=owner) is None
    assert channels.retry_outbox(db, outbox_id=uuid4(), admin=owner) is None
    events = db.scalars(select(AuditLog).where(
        AuditLog.resource_id == row.id, AuditLog.action == 'support_channel.delivery_retried',
    )).all()
    assert len(events) == 1
    event = events[0]
    assert event.organization_id == ticket.organization_id and event.user_id == owner.id
    assert event.resource_type == 'support_channel_outbox'
    assert event.new_value == {'channel': 'telegram'}


def add_token(db, owner, channel, *, expired=False):
    raw = uuid4().hex * 2
    token = SupportChannelLinkToken(
        organization_id=owner.organization_id, user_id=owner.id, channel=channel,
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        expires_at=utcnow() + timedelta(minutes=-1 if expired else 10),
    )
    db.add(token)
    db.flush()
    return raw, token


def pair(db, raw, chat, *, channel='telegram', **kwargs):
    return channels.consume_link_token(
        db, channel=channel, raw_token=raw, external_chat_id=chat,
        external_user_id='sender', display_name='  ' + 'N' * 121 + '  ', **kwargs,
    )


@pytest.mark.parametrize('channel', ['telegram', 'whatsapp'])
def test_pairing_creates_one_link_and_consumes_same_owner_tokens(db_session, owner, channel):
    db = db_session
    chat = uuid4().hex
    raw, token = add_token(db, owner, channel)
    event_at = utcnow() - timedelta(hours=2)
    before = utcnow()
    link, created = pair(db, raw, chat, channel=channel, now=event_at)
    assert created is True
    db.commit()
    db.refresh(token)
    db.refresh(link)
    assert (link.organization_id, link.user_id) == (owner.organization_id, owner.id)
    assert (link.external_chat_id, link.external_user_id) == (chat, 'sender')
    assert link.display_name == 'N' * 120
    assert link.last_inbound_at == (event_at if channel == 'whatsapp' else None)
    assert before <= token.consumed_at <= utcnow()
    assert link.linked_at == token.consumed_at
    assert pair(db, raw, chat, channel=channel) == (link, False)
    assert pair(db, raw, 'other-chat', channel=channel) is None

    followup, second_token = add_token(db, owner, channel)
    assert pair(db, followup, 'other-chat', channel=channel) is None
    db.refresh(second_token)
    assert second_token.consumed_at is None
    assert pair(db, followup, chat, channel=channel) == (link, False)
    db.commit()
    db.refresh(second_token)
    assert second_token.consumed_at is not None
    assert db.scalars(select(SupportChannelLink.id).where(
        SupportChannelLink.user_id == owner.id, SupportChannelLink.channel == channel,
    )).all() == [link.id]
    link.revoked_at = utcnow()
    db.commit()
    assert pair(db, raw, chat, channel=channel) is None


def test_pairing_rejects_bad_expired_and_foreign_claims(db_session, owner, register_org):
    db = db_session
    other = db.get(User, UUID(register_org()['user']['id']))
    foreign = add_link(db, other)
    raw, token = add_token(db, owner, 'telegram')
    expired_raw, expired = add_token(db, owner, 'telegram', expired=True)
    for rejected, channel, chat, event_at in [
        ('', 'telegram', foreign.external_chat_id, utcnow()),
        ('x' * 65, 'telegram', foreign.external_chat_id, utcnow()),
        (raw, 'unknown', foreign.external_chat_id, utcnow()),
        (raw, 'whatsapp', uuid4().hex, utcnow()),
        (expired_raw, 'telegram', uuid4().hex, utcnow() - timedelta(days=1)),
        (raw, 'telegram', foreign.external_chat_id, utcnow()),
    ]:
        assert pair(db, rejected, chat, channel=channel, now=event_at) is None
    db.refresh(token)
    db.refresh(expired)
    db.refresh(foreign)
    assert token.consumed_at is None and expired.consumed_at is None
    assert foreign.user_id == other.id and foreign.revoked_at is None
    assert db.scalar(select(SupportChannelLink.id).where(SupportChannelLink.user_id == owner.id)) is None


def receive(db, link, message_id, text, **overrides):
    args = dict(
        channel=link.channel, external_chat_id=link.external_chat_id,
        external_user_id='sender', external_message_id=message_id, text=text,
    )
    args.update(overrides)
    return channels.ingest_text_message(db, **args)


@pytest.mark.parametrize(('text', 'extra', 'state'), [
    ('  ', {}, 'empty'),
    ('x' * 8001, {}, 'too_long'),
    ('', {'attachment': {'data': 'not bytes'}}, 'invalid_attachment'),
    ('', {'attachment': {'data': b''}}, 'invalid_attachment'),
    ('ok', {'external_chat_id': ''}, 'invalid'),
    ('ok', {'external_message_id': ''}, 'invalid'),
    ('ok', {'external_message_id': ''}, 'invalid'),
    ('ok', {'external_chat_id': 'unknown-chat'}, 'unlinked'),
])
def test_inbound_validation_creates_no_ticket(db_session, owner, text, extra, state):
    db = db_session
    link = add_link(db, owner)
    assert receive(db, link, uuid4().hex, text, **extra) == {'state': state}
    db.refresh(link)
    assert link.last_inbound_at is None
    assert db.scalar(select(SupportTicket.id).where(SupportTicket.channel_link_id == link.id)) is None


def test_inbound_rejects_unsupported_channel_and_oversized_attachment(db_session, owner):
    db = db_session
    link = add_link(db, owner)
    with pytest.raises(ValueError, match='^Unsupported support channel[.]$'):
        receive(db, link, uuid4().hex, 'hello', channel='unknown')
    assert receive(db, link, uuid4().hex, '', attachment={
        'data': b'x' * (channels.MAX_SUPPORT_ATTACHMENT_BYTES + 1),
    }) == {'state': 'attachment_too_large'}
    assert db.scalar(select(SupportTicket.id).where(SupportTicket.channel_link_id == link.id)) is None
    db.refresh(link)
    assert link.last_inbound_at is None


def test_inbound_persists_private_attachment_deduplicates_and_reuses_ticket(db_session, owner, store):
    db = db_session
    link = add_link(db, owner, 'whatsapp')
    event_at = utcnow() - timedelta(minutes=2)
    received_at = event_at + timedelta(minutes=1)
    first_id = uuid4().hex
    payload = b'private'
    received = receive(
        db, link, first_id, '  ', now=event_at, received_at=received_at, display_name='  Customer  ',
        attachment={'data': payload, 'filename': '../voice.txt', 'content_type': 'text/plain; charset=utf-8'},
    )
    assert set(received) == {'state', 'ticket_id', 'message_id', 'user_id'}
    assert received['state'] == 'received' and received['user_id'] == str(owner.id)
    db.commit()
    message = db.get(SupportTicketMessage, UUID(received['message_id']))
    ticket = db.get(SupportTicket, UUID(received['ticket_id']))
    attachment = db.scalars(select(SupportTicketAttachment).where(
        SupportTicketAttachment.message_id == message.id,
    )).one()
    assert (message.ticket_id, message.organization_id, message.author_user_id) == (ticket.id, owner.organization_id, owner.id)
    assert (message.author_kind, message.provider, message.external_message_id) == ('user', 'whatsapp', first_id)
    assert message.body == 'Attachment received: ../voice.txt' and message.created_at == event_at
    assert ticket.last_message_at == received_at and ticket.status == 'waiting_on_admin'
    assert (attachment.filename, attachment.content_type, attachment.byte_size) == ('voice.txt', 'text/plain', len(payload))
    assert attachment.sha256 == hashlib.sha256(payload).hexdigest()
    assert store.get(organization_id=owner.organization_id, owner_user_id=owner.id, attachment_id=attachment.id) == payload

    assert receive(db, link, first_id, 'replacement text') == {'state': 'duplicate'}
    ticket.status = 'waiting_on_user'
    db.flush()
    later_receipt = received_at + timedelta(seconds=30)
    late = receive(
        db, link, uuid4().hex, '  ' + 'x' * 8000 + '  ',
        now=event_at - timedelta(seconds=1), received_at=later_receipt, display_name='Replacement',
    )
    assert late['state'] == 'received' and late['ticket_id'] == received['ticket_id']
    db.commit()
    db.refresh(link)
    db.refresh(ticket)
    assert link.display_name == 'Customer' and link.last_inbound_at == event_at
    assert ticket.status == 'waiting_on_admin' and ticket.last_message_at == later_receipt
    messages = db.scalars(select(SupportTicketMessage).where(SupportTicketMessage.ticket_id == ticket.id)).all()
    assert {str(item.id): item.body for item in messages} == {
        received['message_id']: 'Attachment received: ../voice.txt', late['message_id']: 'x' * 8000,
    }


def test_inbound_propagates_email_enqueue_database_error_and_caller_can_roll_back(db_session, owner, monkeypatch):
    db = db_session
    link = add_link(db, owner)
    db.commit()
    message_id = uuid4().hex
    # The configured recipient exceeds the PostgreSQL email outbox column width.
    monkeypatch.setattr(channels.settings, 'SUPPORT_EMAIL', 'x' * 321 + '@example.test')
    with pytest.raises(DataError) as error:
        with db.begin_nested():
            receive(db, link, message_id, 'Please help', display_name='Customer')
    sqlstate = getattr(error.value.orig, 'sqlstate', None) or getattr(error.value.orig, 'pgcode', None)
    assert sqlstate == '22001'
    db.refresh(link)
    assert link.display_name is None and link.last_inbound_at is None
    assert db.scalar(select(SupportTicket.id).where(SupportTicket.channel_link_id == link.id)) is None
    assert db.scalar(select(SupportTicketMessage.id).where(
        SupportTicketMessage.external_message_id == message_id,
    )) is None


def test_inbound_propagates_storage_failure_and_caller_can_roll_back(db_session, owner, store, monkeypatch):
    db = db_session
    link = add_link(db, owner)
    db.commit()
    message_id = uuid4().hex

    def unavailable(**kwargs):
        raise OSError('storage unavailable')

    monkeypatch.setattr(store, 'restore_transactionally', unavailable)
    with pytest.raises(OSError, match='^storage unavailable$'):
        with db.begin_nested():
            receive(db, link, message_id, '', attachment={'data': b'private'})
    db.refresh(link)
    assert link.last_inbound_at is None
    assert db.scalar(select(SupportTicket.id).where(SupportTicket.channel_link_id == link.id)) is None
    assert db.scalar(select(SupportTicketMessage.id).where(
        SupportTicketMessage.external_message_id == message_id,
    )) is None
