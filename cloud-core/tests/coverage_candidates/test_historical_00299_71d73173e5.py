import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from starlette.exceptions import HTTPException

from app.core.middleware import BodySizeLimitMiddleware


@pytest.mark.parametrize(
    ('scope', 'incoming', 'outgoing'),
    [
        ({'type': 'lifespan'}, {'type': 'lifespan.startup'}, {'type': 'lifespan.startup.complete'}),
        ({'type': 'websocket'}, {'type': 'websocket.connect'}, {'type': 'websocket.accept'}),
    ],
    ids=['lifespan', 'websocket'],
)
def test_non_http_scope_is_forwarded_unchanged(scope, incoming, outgoing):
    receive = AsyncMock(return_value=incoming)
    send = AsyncMock()
    result = object()

    async def downstream(forwarded_scope, forwarded_receive, forwarded_send):
        assert forwarded_scope is scope
        assert forwarded_receive is receive
        assert forwarded_send is send
        assert await forwarded_receive() == incoming
        await forwarded_send(outgoing)
        return result

    middleware = BodySizeLimitMiddleware(downstream, max_bytes=0)

    assert asyncio.run(middleware(scope, receive, send)) is result
    receive.assert_awaited_once_with()
    send.assert_awaited_once_with(outgoing)


@pytest.mark.parametrize('content_length', [b'garbage', b'4.5', b'', b'5'],
                         ids=['text', 'fractional', 'empty', 'over-limit'])
def test_invalid_or_oversized_content_length_is_rejected_before_body_read(content_length):
    scope = {
        'type': 'http',
        'method': 'POST',
        'path': '/echo',
        'headers': [(b'content-type', b'application/octet-stream'),
                    (b'content-length', content_length)],
    }
    receive = AsyncMock()
    send = AsyncMock()
    downstream = AsyncMock()
    middleware = BodySizeLimitMiddleware(downstream, max_bytes=4)

    asyncio.run(middleware(scope, receive, send))

    downstream.assert_not_called()
    receive.assert_not_called()
    assert send.await_count == 2
    start, body = [call.args[0] for call in send.await_args_list]
    assert start['type'] == 'http.response.start'
    assert start['status'] == 413
    headers = dict(start['headers'])
    assert headers[b'content-type'] == b'application/json'
    assert int(headers[b'content-length']) == len(body['body'])
    assert body['type'] == 'http.response.body'
    assert body.get('more_body', False) is False
    assert json.loads(body['body']) == {
        'error': {'code': 'payload_too_large', 'message': 'Request body is too large.'},
    }


def test_body_at_declared_limit_reaches_downstream():
    scope = {'type': 'http', 'method': 'POST', 'path': '/echo',
             'headers': [(b'content-length', b'4')]}
    chunk = {'type': 'http.request', 'body': b'abcd', 'more_body': False}
    receive = AsyncMock(return_value=chunk)
    send = AsyncMock()
    response_start = {'type': 'http.response.start', 'status': 200, 'headers': []}
    response_body = {'type': 'http.response.body', 'body': b'abcd'}

    async def downstream(forwarded_scope, forwarded_receive, forwarded_send):
        assert forwarded_scope is scope
        message = await forwarded_receive()
        assert message == chunk
        await forwarded_send(response_start)
        await forwarded_send({'type': 'http.response.body', 'body': message['body']})

    asyncio.run(BodySizeLimitMiddleware(downstream, max_bytes=4)(scope, receive, send))

    receive.assert_awaited_once_with()
    assert [call.args[0] for call in send.await_args_list] == [response_start, response_body]


def test_chunk_without_content_length_is_rejected_when_total_crosses_limit():
    scope = {'type': 'http', 'method': 'POST', 'path': '/echo', 'headers': []}
    at_limit = {'type': 'http.request', 'body': b'abcd', 'more_body': True}
    over_limit = {'type': 'http.request', 'body': b'e', 'more_body': False}
    receive = AsyncMock(side_effect=[at_limit, over_limit])
    send = AsyncMock()

    async def downstream(_scope, forwarded_receive, _send):
        assert await forwarded_receive() == at_limit
        await forwarded_receive()

    middleware = BodySizeLimitMiddleware(downstream, max_bytes=4)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(middleware(scope, receive, send))

    assert exc_info.value.status_code == 413
    assert exc_info.value.detail == 'Request body is too large.'
    assert receive.await_count == 2
    send.assert_not_called()
