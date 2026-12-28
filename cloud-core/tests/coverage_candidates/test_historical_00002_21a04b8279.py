from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.auth_session import AuthSession
from app.models.enums import OrganizationStatus, UserStatus
from app.models.organization import Organization
from app.models.user import User
from app.services import auth_session_service as service


@pytest.fixture
def owner(db_session, register_org):
    user = db_session.get(User, UUID(register_org()['user']['id']))
    assert user is not None
    return user


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = datetime.now(timezone.utc).replace(microsecond=0)

    clock = Clock()
    monkeypatch.setattr(service, '_now', lambda: clock.now)
    return clock


@pytest.fixture
def browser(db_session, owner, clock):
    return service.start(db_session, user=owner, session_kind='browser',
                         user_agent='original agent', ip='192.0.2.10')


def assert_private_failure(outcome, kind):
    assert (outcome.kind, outcome.cookie, outcome.user, outcome.session) == (kind, None, None, None)


def session_state(row):
    return (row.session_kind, row.expires_at, row.keep_signed_in, row.persistence_decided_at,
            row.token_hash, row.previous_token_hash, row.previous_until, row.rotations,
            row.last_used_at, row.user_agent, row.ip, row.revoked_at, row.revoked_reason)


def audit_count(db, row, action):
    return db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == action, AuditLog.resource_type == 'auth_session',
        AuditLog.resource_id == row.id, AuditLog.user_id == row.user_id,
        AuditLog.organization_id == row.organization_id,
    ))


@pytest.mark.parametrize('kind', ['browser', 'native'])
def test_start_persists_bounded_session(db_session, owner, clock, kind):
    outcome = service.start(db_session, user=owner, session_kind=kind,
                            user_agent='  ' + 'a' * 201 + '  ', ip='  192.0.2.4  ')
    assert outcome.kind == 'ok'
    assert outcome.user.id == owner.id
    row = outcome.session
    db_session.refresh(row)
    lifetime = timedelta(hours=1) if kind == 'browser' else timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    assert row.user_id == owner.id
    assert row.organization_id == owner.organization_id
    assert row.session_kind == kind
    assert row.expires_at == clock.now + lifetime
    assert row.last_used_at == clock.now
    assert row.user_agent == 'a' * 200
    assert row.ip == '192.0.2.4'
    assert row.keep_signed_in is False
    assert row.persistence_decided_at is None
    assert row.rotations == 0
    session_id, secret = outcome.cookie.split('.')
    assert UUID(session_id) == row.id
    assert secret and secret != row.token_hash
    assert audit_count(db_session, row, 'auth.session_started') == 1


def test_start_rejects_unknown_kind_without_inserting(db_session, owner):
    sessions = select(func.count()).select_from(AuthSession).where(AuthSession.user_id == owner.id)
    before = db_session.scalar(sessions)
    with pytest.raises(ValueError, match='session_kind'):
        service.start(db_session, user=owner, session_kind='legacy')
    assert db_session.scalar(sessions) == before


def test_verify_without_lock_returns_only_session(db_session, browser, clock):
    row = browser.session
    before = session_state(row)
    outcome = service._verified_session(db_session, cookie=browser.cookie, now=clock.now, lock=False)
    assert outcome.kind == 'ok'
    assert outcome.session.id == row.id
    assert outcome.user is None
    assert outcome.cookie is None
    db_session.refresh(row)
    assert session_state(row) == before
    missing = f'{uuid4()}.test-secret'
    assert_private_failure(service._verified_session(db_session, cookie=missing, now=clock.now, lock=False), 'invalid')


@pytest.mark.parametrize('inactive_state', ['suspended_user', 'deleted_user', 'suspended_org'])
def test_active_user_revokes_inactive_account(db_session, browser, owner, clock, inactive_state):
    assert service._active_user(db_session, browser.session, now=clock.now).id == owner.id
    if inactive_state == 'suspended_user':
        owner.status = UserStatus.SUSPENDED
    elif inactive_state == 'deleted_user':
        owner.deleted_at = clock.now
    else:
        db_session.get(Organization, owner.organization_id).status = OrganizationStatus.SUSPENDED
    db_session.commit()
    row = browser.session
    assert service._active_user(db_session, row, now=clock.now) is None
    db_session.refresh(row)
    assert (row.revoked_at, row.revoked_reason) == (clock.now, 'logout')


@pytest.mark.parametrize('call', [service.rotate, service.read_persistence, service.choose_persistence])
@pytest.mark.parametrize('state', ['missing_cookie', 'inactive', 'expired', 'revoked'])
def test_operations_propagate_session_failures(db_session, browser, owner, clock, call, state):
    row = browser.session
    cookie = browser.cookie
    if state == 'missing_cookie':
        cookie = None
    elif state == 'inactive':
        owner.status = UserStatus.SUSPENDED
    elif state == 'expired':
        clock.now = row.expires_at
    else:
        row.revoked_at = clock.now - timedelta(seconds=1)
        row.revoked_reason = 'logout'
    db_session.commit()
    before = session_state(row)
    kwargs = {'keep_signed_in': True} if call is service.choose_persistence else {}
    outcome = call(db_session, cookie=cookie, **kwargs)
    expected = {'missing_cookie': 'invalid', 'inactive': 'user_inactive',
                'expired': 'expired', 'revoked': 'revoked'}
    assert_private_failure(outcome, expected[state])
    db_session.refresh(row)
    if state in {'inactive', 'expired'}:
        reason = 'logout' if state == 'inactive' else 'expired'
        assert session_state(row) == (*before[:-2], clock.now, reason)
    else:
        assert session_state(row) == before


@pytest.mark.parametrize('expected_kind', ['unknown', 'native'])
def test_rotate_rejects_unrecognized_or_mismatched_kind(db_session, browser, expected_kind):
    row = browser.session
    before = session_state(row)
    result = service.rotate(db_session, cookie=browser.cookie, expected_kind=expected_kind)
    assert_private_failure(result, 'invalid')
    db_session.refresh(row)
    assert session_state(row) == before
    assert service.read_persistence(db_session, cookie=browser.cookie).kind == 'ok'


@pytest.mark.parametrize(('expected_kind', 'age_minutes', 'result_kind'), [
    (None, 60, 'ok'), ('native', 60, 'ok'), ('browser', 59, 'ok'), ('browser', 60, 'expired'),
])
def test_rotate_legacy_session(db_session, browser, clock, expected_kind, age_minutes, result_kind):
    row = browser.session
    row.session_kind = 'legacy'
    created_at = clock.now - timedelta(minutes=age_minutes)
    original_expiry = clock.now + timedelta(days=2)
    row.created_at = created_at
    row.expires_at = original_expiry
    db_session.commit()
    before = session_state(row)
    result = service.rotate(db_session, cookie=browser.cookie, expected_kind=expected_kind)
    db_session.refresh(row)
    assert row.session_kind == (expected_kind or 'legacy')
    expected_expiry = created_at + timedelta(hours=1) if expected_kind == 'browser' else original_expiry
    assert row.expires_at == expected_expiry
    if result_kind == 'expired':
        assert_private_failure(result, 'expired')
        assert row.rotations == before[7]
        assert row.token_hash == before[4]
        assert (row.revoked_at, row.revoked_reason) == (clock.now, 'expired')
    else:
        assert result.kind == 'ok'
        assert result.session.id == row.id
        assert result.user.id == row.user_id
        assert result.cookie and result.cookie != browser.cookie
        assert row.rotations == before[7] + 1
        assert row.revoked_at is None


def test_rotate_accepts_retry_inside_grace_and_revokes_at_boundary(db_session, browser, clock):
    row = browser.session
    initial_hash = row.token_hash
    initial_expiry = row.expires_at
    clock.now += timedelta(seconds=1)
    first = service.rotate(db_session, cookie=browser.cookie, expected_kind='browser',
                           user_agent='  updated agent  ', ip='  ')
    assert first.kind == 'ok'
    assert first.cookie and first.cookie != browser.cookie
    db_session.refresh(row)
    assert row.previous_token_hash == initial_hash
    assert row.previous_until == clock.now + timedelta(seconds=30)
    assert row.user_agent == 'updated agent'
    assert row.ip == '192.0.2.10'
    clock.now += timedelta(seconds=29)
    retry = service.rotate(db_session, cookie=browser.cookie, ip='  192.0.2.20  ')
    assert retry.kind == 'ok'
    assert retry.cookie and retry.cookie not in (first.cookie, browser.cookie)
    db_session.refresh(row)
    assert row.rotations == 2
    assert row.last_used_at == clock.now
    assert row.expires_at == initial_expiry
    assert row.user_agent == 'updated agent'
    assert row.ip == '192.0.2.20'
    clock.now += timedelta(seconds=30)
    assert_private_failure(service.rotate(db_session, cookie=first.cookie), 'reuse_detected')
    db_session.refresh(row)
    assert (row.revoked_at, row.revoked_reason) == (clock.now, 'reuse_detected')
    assert row.rotations == 2
    assert audit_count(db_session, row, 'auth.session_reuse_detected') == 1
    assert_private_failure(service.rotate(db_session, cookie=retry.cookie), 'revoked')


@pytest.mark.parametrize('kind', ['native', 'legacy'])
def test_persistence_operations_reject_nonbrowser_session(db_session, browser, kind):
    row = browser.session
    row.session_kind = kind
    db_session.commit()
    before = session_state(row)
    assert_private_failure(service.read_persistence(db_session, cookie=browser.cookie), 'invalid')
    assert_private_failure(service.choose_persistence(db_session, cookie=browser.cookie, keep_signed_in=True), 'invalid')
    db_session.refresh(row)
    assert session_state(row) == before


@pytest.mark.parametrize('keep_signed_in', [False, True])
def test_persistence_choice_can_be_repeated_but_cannot_be_changed(db_session, browser, clock, keep_signed_in):
    row = browser.session
    row.created_at = clock.now - timedelta(minutes=30)
    db_session.commit()
    initial_hash = row.token_hash
    before = session_state(row)
    undecided = service.read_persistence(db_session, cookie=browser.cookie)
    assert undecided.kind == 'ok'
    assert undecided.cookie is None
    assert undecided.session.id == row.id
    assert undecided.user.id == row.user_id
    assert undecided.session.persistence_decided_at is None
    db_session.refresh(row)
    assert session_state(row) == before

    clock.now += timedelta(minutes=5)
    decided_at = clock.now
    expected_expiry = decided_at + timedelta(days=30) if keep_signed_in else row.created_at + timedelta(hours=1)
    chosen = service.choose_persistence(db_session, cookie=browser.cookie, keep_signed_in=keep_signed_in)
    assert chosen.kind == 'ok'
    assert chosen.cookie and chosen.cookie != browser.cookie
    assert chosen.user.id == row.user_id
    assert chosen.session.id == row.id
    db_session.refresh(row)
    assert row.keep_signed_in is keep_signed_in
    assert row.persistence_decided_at == decided_at
    assert row.expires_at == expected_expiry
    assert row.last_used_at == decided_at
    assert row.rotations == 1
    assert row.previous_token_hash == initial_hash
    assert row.token_hash != initial_hash

    clock.now += timedelta(minutes=1)
    before = session_state(row)
    conflict = service.choose_persistence(db_session, cookie=chosen.cookie, keep_signed_in=not keep_signed_in)
    assert conflict.kind == 'already_decided'
    assert conflict.cookie is None
    assert conflict.user.id == row.user_id
    assert conflict.session.id == row.id
    db_session.refresh(row)
    assert session_state(row) == before

    repeated = service.choose_persistence(db_session, cookie=chosen.cookie, keep_signed_in=keep_signed_in)
    assert repeated.kind == 'ok'
    assert repeated.cookie and repeated.cookie != chosen.cookie
    db_session.refresh(row)
    assert row.expires_at == expected_expiry
    assert row.persistence_decided_at == decided_at
    assert row.rotations == 2
    assert row.last_used_at == clock.now
    assert audit_count(db_session, row, 'auth.session_persistence_selected') == 1
    before = session_state(row)
    read = service.read_persistence(db_session, cookie=repeated.cookie)
    assert read.kind == 'ok'
    assert read.cookie is None
    assert read.session.id == row.id
    assert read.user.id == row.user_id
    assert read.session.keep_signed_in is keep_signed_in
    db_session.refresh(row)
    assert session_state(row) == before


def test_declining_persistence_cannot_extend_a_shorter_expiry(db_session, browser, clock):
    row = browser.session
    row.created_at = clock.now
    earlier_expiry = clock.now + timedelta(minutes=10)
    row.expires_at = earlier_expiry
    db_session.commit()
    result = service.choose_persistence(db_session, cookie=browser.cookie, keep_signed_in=False)
    assert result.kind == 'ok'
    db_session.refresh(row)
    assert row.expires_at == earlier_expiry
    assert row.persistence_decided_at == clock.now


def test_declining_persistence_revokes_at_original_browser_deadline(db_session, browser, clock):
    row = browser.session
    row.created_at = clock.now - timedelta(hours=1)
    assert row.expires_at > clock.now
    db_session.commit()
    original_hash = row.token_hash
    outcome = service.choose_persistence(db_session, cookie=browser.cookie, keep_signed_in=False)
    assert_private_failure(outcome, 'expired')
    db_session.refresh(row)
    assert row.expires_at == clock.now
    assert row.revoked_at == clock.now
    assert row.revoked_reason == 'expired'
    assert row.keep_signed_in is False
    assert row.persistence_decided_at == clock.now
    assert row.token_hash == original_hash
    assert row.rotations == 0
    assert audit_count(db_session, row, 'auth.session_persistence_selected') == 0
