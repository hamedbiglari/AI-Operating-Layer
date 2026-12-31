import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, select
from sqlalchemy.exc import DataError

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
    event_row = events[0]
    assert event_row.organization_id == ticket.organization_id and event_row.user_id == owner.id
    assert event_row.resource_type == 'support_channel_outbox'
    assert event_row.new_value == {'channel': 'telegram'}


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


def test_pairing_rejects_token_after_owner_deletion(db_session, owner):
    db = db_session
    raw, token = add_token(db, owner, 'telegram')
    token_id = token.id
    owner_id = owner.id
    organization_id = owner.organization_id
    chat = uuid4().hex
    assert db.scalar(select(SupportChannelLinkToken.id).where(
        SupportChannelLinkToken.id == token_id,
    )) == token_id

    db.execute(delete(User.__table__).where(User.__table__.c.id == owner_id))

    assert db.scalar(select(User.id).where(User.id == owner_id)) is None
    assert db.scalar(select(SupportChannelLinkToken.id).where(
        SupportChannelLinkToken.id == token_id,
    )) is None
    assert pair(db, raw, chat) is None
    assert db.scalar(select(SupportChannelLink.id).where(
        SupportChannelLink.channel == 'telegram', SupportChannelLink.external_chat_id == chat,
    )) is None
    assert db.scalar(select(AuditLog.id).where(
        AuditLog.organization_id == organization_id, AuditLog.action == 'support_channel.linked',
    )) is None


def test_pairing_leaves_token_unused_when_owner_lookup_returns_no_row(db_session, owner):
    db = db_session
    raw, token = add_token(db, owner, 'telegram')
    owner_id = owner.id
    organization_id = owner.organization_id
    chat = uuid4().hex
    db.commit()
    owner_lookups = []

    def hide_owner(execution):
        # The cascading foreign key prevents constructing a genuine orphan.
        if execution.is_select and execution.bind_mapper is User.__mapper__:
            owner_lookups.append(execution.statement)
            execution.statement = execution.statement.where(User.id != owner_id)

    event.listen(db, 'do_orm_execute', hide_owner)
    try:
        assert pair(db, raw, chat) is None
    finally:
        event.remove(db, 'do_orm_execute', hide_owner)

    assert len(owner_lookups) == 1
    db.flush()
    db.refresh(token)
    assert token.consumed_at is None
    assert db.scalars(select(SupportChannelLink.id).where(
        SupportChannelLink.user_id == owner_id,
    )).all() == []
    audit_query = select(AuditLog.id).where(
        AuditLog.organization_id == organization_id,
        AuditLog.action == 'support_channel.linked',
    )
    assert db.scalars(audit_query).all() == []

    link, created = pair(db, raw, chat)
    assert created is True
    db.flush()
    db.refresh(token)
    assert (link.user_id, link.organization_id, link.external_chat_id) == (owner_id, organization_id, chat)
    assert token.consumed_at == link.linked_at
    assert len(db.scalars(audit_query).all()) == 1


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
