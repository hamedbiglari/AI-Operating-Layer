import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call
from uuid import UUID

import pytest
from fastapi import HTTPException, Response


@pytest.fixture
def redis_boundary(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'test')
    from app.security import rate_limit

    url = 'redis://rate-limit.test:6379/0'
    monkeypatch.setattr(rate_limit.settings, 'REDIS_URL', url)
    redis_module = ModuleType('redis')
    client = Mock(spec_set=['ping', 'incr', 'expire', 'ttl'])
    from_url = Mock(return_value=client)
    redis_module.Redis = SimpleNamespace(from_url=from_url)
    monkeypatch.setitem(sys.modules, 'redis', redis_module)
    return rate_limit, url, from_url, client


def test_redis_client_uses_configured_url_and_bounded_timeouts(redis_boundary):
    rate_limit, url, from_url, client = redis_boundary

    assert rate_limit._redis_client() is client
    from_url.assert_called_once_with(
        url, socket_connect_timeout=0.25, socket_timeout=0.25
    )
    assert client.mock_calls == []


def test_redis_client_returns_none_when_factory_fails(redis_boundary):
    rate_limit, url, from_url, client = redis_boundary
    from_url.side_effect = ValueError('invalid Redis configuration')

    assert rate_limit._redis_client() is None
    from_url.assert_called_once_with(
        url, socket_connect_timeout=0.25, socket_timeout=0.25
    )
    assert client.mock_calls == []


def test_redis_client_returns_none_when_redis_cannot_be_imported(redis_boundary, monkeypatch):
    rate_limit, _, from_url, _ = redis_boundary
    monkeypatch.setitem(sys.modules, 'redis', None)

    assert rate_limit._redis_client() is None
    from_url.assert_not_called()


def test_redis_available_is_false_without_a_client(redis_boundary):
    rate_limit, _, from_url, client = redis_boundary
    from_url.side_effect = ValueError('invalid Redis configuration')

    assert rate_limit.redis_available() is False
    assert from_url.call_count == 1
    client.ping.assert_not_called()


@pytest.mark.parametrize('reply, expected', [(True, True), (False, False)])
def test_redis_available_reflects_ping_reply(redis_boundary, reply, expected):
    rate_limit, _, _, client = redis_boundary
    client.ping.return_value = reply

    assert rate_limit.redis_available() is expected
    client.ping.assert_called_once_with()


def test_redis_available_recovers_after_ping_timeout(redis_boundary):
    rate_limit, _, _, client = redis_boundary
    client.ping.side_effect = [TimeoutError('Redis PING timed out'), True]

    assert rate_limit.redis_available() is False
    assert rate_limit.redis_available() is True
    assert client.ping.call_args_list == [call(), call()]


@pytest.fixture
def identity(redis_boundary):
    rate_limit, _, _, _ = redis_boundary
    return rate_limit.MachineIdentity(
        installation_id=UUID(int=1),
        organization_id=UUID(int=2),
        site_id=None,
        credential_id=UUID(int=3),
        adapter_type='wordpress',
        scopes=frozenset(),
    )


def test_dependency_allows_the_last_request_and_rejects_the_next(redis_boundary, identity):
    rate_limit, _, _, client = redis_boundary
    dependency = rate_limit.rate_limited(limit=2)
    client.incr.side_effect = [1, 2, 3]
    client.ttl.side_effect = [60, 42, 17]
    key = f'ratelimit:installation:{identity.installation_id}'

    for remaining in (1, 0):
        response = Response()
        assert dependency(response=response, identity=identity) is identity
        assert response.headers['X-RateLimit-Limit'] == '2'
        assert response.headers['X-RateLimit-Remaining'] == str(remaining)

    response = Response()
    with pytest.raises(HTTPException) as caught:
        dependency(response=response, identity=identity)

    assert caught.value.status_code == 429
    assert caught.value.detail == 'Rate limit exceeded for this installation.'
    assert caught.value.headers == {'Retry-After': '17'}
    assert response.headers['X-RateLimit-Limit'] == '2'
    assert response.headers['X-RateLimit-Remaining'] == '0'
    assert client.mock_calls == [
        call.incr(key), call.expire(key, 60), call.ttl(key),
        call.incr(key), call.ttl(key),
        call.incr(key), call.ttl(key),
    ]


@pytest.mark.parametrize('failure_point', ['constructor', 'increment'])
def test_dependency_fails_open_during_redis_outage(redis_boundary, identity, caplog, failure_point):
    rate_limit, _, from_url, client = redis_boundary
    if failure_point == 'constructor':
        from_url.side_effect = ConnectionError('Redis unavailable')
    else:
        client.incr.side_effect = ConnectionError('Redis unavailable')
    response = Response()
    dependency = rate_limit.rate_limited(limit=5)

    assert dependency(response=response, identity=identity) is identity
    assert response.headers['X-RateLimit-Limit'] == '5'
    assert response.headers['X-RateLimit-Remaining'] == '5'
    assert 'Retry-After' not in response.headers
    assert from_url.call_count == 1
    if failure_point == 'constructor':
        assert client.mock_calls == []
    else:
        key = f'ratelimit:installation:{identity.installation_id}'
        assert client.mock_calls == [call.incr(key)]
        assert any(
            record.name == rate_limit.__name__
            and record.levelname == 'WARNING'
            and record.getMessage() == 'Rate limiter unavailable; allowing request'
            and getattr(record, 'installation_id', None) == str(identity.installation_id)
            for record in caplog.records
        )
