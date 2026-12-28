import json
from unittest.mock import Mock

import httpx
import pytest

from app.integrations.llm import anthropic
from app.integrations.llm.base import AdapterError, InvocationPermitError, ModelRequest
from app.models.enums import AIExecutionStatus


FAKE_KEY = 'test-anthropic-key'
MODEL = 'test-model'
PROMPT = 'private test prompt'
BASE_URL = 'https://anthropic.example.invalid'


@pytest.fixture
def authorized_execution(monkeypatch):
    execution = object()
    permit = Mock()
    monkeypatch.setattr(anthropic, 'require_invocation_permit', permit)
    yield execution, permit
    permit.assert_called_once_with(execution)


@pytest.fixture
def adapter_factory(monkeypatch):
    monkeypatch.setattr(anthropic.settings, 'ANTHROPIC_API_BASE_URL', BASE_URL + '/')
    monkeypatch.setattr(anthropic.settings, 'AI_MAX_RESPONSE_BYTES', 4096)

    def make(handler, *, key=FAKE_KEY):
        return anthropic.AnthropicAdapter(
            transport=httpx.MockTransport(handler), api_key=key,
        )

    return make


def unexpected_request(request):
    pytest.fail(f'Unexpected HTTP request: {request.method} {request.url}')


def test_invoke_checks_execution_permit_before_reporting_missing_key(adapter_factory):
    adapter = adapter_factory(unexpected_request, key='')

    with pytest.raises(InvocationPermitError, match='without an AIExecution record'):
        adapter.invoke(ModelRequest(PROMPT, 32), model=MODEL, execution=None)


@pytest.mark.parametrize('key', [None, ''], ids=['unset', 'empty-override'])
def test_invoke_missing_key_stops_before_transport(
    key, monkeypatch, adapter_factory, authorized_execution,
):
    monkeypatch.setattr(anthropic.settings, 'ANTHROPIC_API_KEY', None)
    execution, _ = authorized_execution
    adapter = adapter_factory(unexpected_request, key=key)

    with pytest.raises(AdapterError) as caught:
        adapter.invoke(ModelRequest(PROMPT, 32), model=MODEL, execution=execution)

    error = caught.value
    assert error.error_code == 'not_configured'
    assert error.status is AIExecutionStatus.FAILED
    assert error.retryable is False
    assert error.provider_request_id is None
    assert error.safe_message == 'Provider credential is not configured'


@pytest.mark.parametrize(
    'system, headers, usage, provider_stop, expected_id, expected_usage, expected_stop',
    [
        ('System instruction', {'request-id': 'header-id'}, {'input_tokens': 0, 'output_tokens': 3},
         'max_tokens', 'header-id', (0, 3), 'TOKEN_LIMIT'),
        (None, {}, None, 'end_turn', 'body-id', (None, None), 'COMPLETED'),
        ('', {}, {'input_tokens': True, 'output_tokens': -1},
         'refusal', 'body-id', (None, None), 'SAFETY_BLOCKED'),
    ],
)
def test_invoke_serializes_request_and_normalizes_success(
    system, headers, usage, provider_stop, expected_id, expected_usage, expected_stop,
    adapter_factory, authorized_execution,
):
    execution, permit = authorized_execution
    calls = []
    payload = {
        'id': 'body-id',
        'model': 'test-model-version',
        'content': [
            {'type': 'text', 'text': 'first'},
            {'type': 'tool_use', 'text': 'ignored'},
            {'type': 'text', 'text': ' second'},
        ],
        'stop_reason': provider_stop,
    }
    if usage is not None:
        payload['usage'] = usage

    def respond(request):
        permit.assert_called_once_with(execution)
        calls.append(request)
        return httpx.Response(200, headers=headers, json=payload)

    result = adapter_factory(respond).invoke(
        ModelRequest(PROMPT, 32, system=system), model=MODEL, execution=execution,
    )

    request, = calls
    assert request.method == 'POST'
    assert str(request.url) == BASE_URL + '/v1/messages'
    assert request.headers['x-api-key'] == FAKE_KEY
    assert request.headers['anthropic-version'] == '2023-06-01'
    assert request.headers['content-type'] == 'application/json'
    expected_body = {
        'model': MODEL,
        'max_tokens': 32,
        'messages': [{'role': 'user', 'content': PROMPT}],
    }
    if system:
        expected_body['system'] = system
    assert json.loads(request.content) == expected_body
    assert result.text == 'first second'
    assert (result.input_tokens, result.output_tokens) == expected_usage
    assert result.provider_request_id == expected_id
    assert result.model_version == 'test-model-version'
    assert result.stop_reason == expected_stop


@pytest.mark.parametrize(
    'status_code, code, status, retryable, retry_after',
    [
        (401, 'auth_failed', AIExecutionStatus.FAILED, False, None),
        (408, 'timeout', AIExecutionStatus.TIMEOUT, True, 15),
        (429, 'rate_limited', AIExecutionStatus.RATE_LIMITED, True, 15),
        (503, 'provider_error', AIExecutionStatus.FAILED, True, None),
    ],
)
def test_invoke_maps_http_errors_without_exposing_provider_body(
    status_code, code, status, retryable, retry_after, adapter_factory, authorized_execution,
):
    execution, _ = authorized_execution
    headers = {'request-id': 'error-id'}
    if retry_after is not None:
        headers['retry-after'] = str(retry_after)

    def respond(request):
        return httpx.Response(status_code, headers=headers, text=f'{PROMPT} {FAKE_KEY}')

    with pytest.raises(AdapterError) as caught:
        adapter_factory(respond).invoke(ModelRequest(PROMPT, 32), model=MODEL, execution=execution)

    error = caught.value
    assert (error.error_code, error.status, error.retryable) == (code, status, retryable)
    assert error.provider_request_id == 'error-id'
    assert error.retry_after_seconds == retry_after
    assert str(status_code) in error.safe_message
    assert PROMPT not in error.safe_message
    assert FAKE_KEY not in error.safe_message
    assert str(error) == error.safe_message


@pytest.mark.parametrize(
    'failure, code, status, message',
    [
        (httpx.ReadTimeout, 'timeout', AIExecutionStatus.TIMEOUT, 'Provider request timed out'),
        (httpx.ConnectError, 'network_error', AIExecutionStatus.FAILED,
         'Network error contacting provider (ConnectError)'),
    ],
)
def test_invoke_translates_transport_failure(
    failure, code, status, message, adapter_factory, authorized_execution,
):
    execution, _ = authorized_execution

    def respond(request):
        raise failure(f'{PROMPT} {FAKE_KEY}', request=request)

    with pytest.raises(AdapterError) as caught:
        adapter_factory(respond).invoke(ModelRequest(PROMPT, 32), model=MODEL, execution=execution)

    error = caught.value
    assert (error.error_code, error.status, error.retryable) == (code, status, True)
    assert error.provider_request_id is None
    assert error.safe_message == str(error) == message


@pytest.mark.parametrize('raw', [b'{not json', b'{}', b'{"content":[null]}'])
def test_invoke_rejects_malformed_success(raw, adapter_factory, authorized_execution):
    execution, _ = authorized_execution

    def respond(request):
        return httpx.Response(200, content=raw, headers={'request-id': 'malformed-id'})

    with pytest.raises(AdapterError) as caught:
        adapter_factory(respond).invoke(ModelRequest(PROMPT, 32), model=MODEL, execution=execution)

    error = caught.value
    assert error.error_code == 'invalid_response'
    assert error.status is AIExecutionStatus.FAILED
    assert error.retryable is False
    assert error.provider_request_id == 'malformed-id'
    assert error.safe_message == 'Provider returned a malformed response'


class ChunkStream(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    def __iter__(self):
        yield from self.chunks

    def close(self):
        self.closed = True


@pytest.mark.parametrize('extra', [b'', b' '], ids=['at-cap', 'one-byte-over'])
def test_invoke_enforces_cumulative_response_byte_limit(
    extra, monkeypatch, adapter_factory, authorized_execution,
):
    execution, _ = authorized_execution
    raw = b'{"content":[{"type":"text","text":"ok"}]}'
    monkeypatch.setattr(anthropic.settings, 'AI_MAX_RESPONSE_BYTES', len(raw))
    stream = ChunkStream([raw[:10], raw[10:] + extra])

    def respond(request):
        return httpx.Response(200, headers={'request-id': 'stream-id'}, stream=stream)

    adapter = adapter_factory(respond)
    request = ModelRequest(PROMPT, 32)
    if extra:
        with pytest.raises(AdapterError) as caught:
            adapter.invoke(request, model=MODEL, execution=execution)
        error = caught.value
        assert error.error_code == 'response_too_large'
        assert error.status is AIExecutionStatus.FAILED
        assert error.retryable is False
        assert error.provider_request_id == 'stream-id'
        assert error.safe_message == f'Provider response exceeded {len(raw)} bytes'
    else:
        result = adapter.invoke(request, model=MODEL, execution=execution)
        assert result.text == 'ok'
        assert result.provider_request_id == 'stream-id'
    assert stream.closed is True


@pytest.mark.parametrize(
    'http_status, code, status, retryable, message',
    [
        (400, 'invalid_request', AIExecutionStatus.FAILED, False,
         'Provider rejected the request (HTTP 400)'),
        (401, 'auth_failed', AIExecutionStatus.FAILED, False,
         'Provider rejected the credential (HTTP 401)'),
        (402, 'quota_exhausted', AIExecutionStatus.FAILED, False,
         'Provider quota or credit exhausted (HTTP 402)'),
        (403, 'auth_failed', AIExecutionStatus.FAILED, False,
         'Provider rejected the credential (HTTP 403)'),
        (408, 'timeout', AIExecutionStatus.TIMEOUT, True, 'Provider timeout (HTTP 408)'),
        (429, 'rate_limited', AIExecutionStatus.RATE_LIMITED, True,
         'Provider rate limit (HTTP 429)'),
        (499, 'invalid_request', AIExecutionStatus.FAILED, False,
         'Provider rejected the request (HTTP 499)'),
        (500, 'provider_error', AIExecutionStatus.FAILED, True,
         'Provider server error (HTTP 500)'),
    ],
)
@pytest.mark.parametrize('request_id', [None, 'request-id'])
def test_http_error_maps_status_and_preserves_request_id(
    http_status, code, status, retryable, message, request_id,
):
    error = anthropic._http_error(http_status, request_id)

    assert isinstance(error, AdapterError)
    assert error.error_code == code
    assert error.status is status
    assert error.retryable is retryable
    assert error.provider_request_id == request_id
    assert error.retry_after_seconds is None
    assert error.safe_message == str(error) == message
