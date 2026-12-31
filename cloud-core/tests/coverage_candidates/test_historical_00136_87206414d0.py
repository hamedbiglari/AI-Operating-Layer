import json
from types import SimpleNamespace

import httpx
import pytest

import app.ingestion.providers.mathpix as mathpix
from app.ingestion.providers.base import ProviderFailed, ProviderUnavailable


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text='', json_error=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self._json_error = json_error

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._payload


class FakeClient:
    def __init__(self, post_response=None, post_error=None, get_responses=None):
        self.post_response = post_response
        self.post_error = post_error
        self.get_responses = list(get_responses or [])
        self.posts = []
        self.gets = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def post(self, path, **kwargs):
        self.posts.append((path, kwargs))
        if self.post_error is not None:
            raise self.post_error
        return self.post_response

    def get(self, path):
        self.gets.append(path)
        return self.get_responses.pop(0)


class FakeDocument:
    def __init__(self):
        self.config = None
        self.raw_outputs = {}


class FakeProvider(mathpix.MathpixProvider):
    @property
    def version(self):
        return 'test-version'

    def __init__(self, *, available=True, reason='unavailable', client=None, status=None):
        self._available = available
        self._reason = reason
        self._fake_client = client
        self._status = status or {'status': 'completed', 'num_pages': 1}
        self.poll_calls = []
        self.raise_calls = []

    def availability(self):
        return SimpleNamespace(available=self._available, reason=self._reason)

    def _client(self):
        return self._fake_client

    def _poll(self, client, pdf_id):
        self.poll_calls.append((client, pdf_id))
        return self._status

    def _raise_for(self, resp, what):
        self.raise_calls.append((resp, what))


def _write_pdf(tmp_path):
    path = tmp_path / 'document.pdf'
    path.write_bytes(b'%PDF-1.4')
    return path


def test_extract_raises_when_provider_unavailable(tmp_path):
    provider = FakeProvider(available=False, reason='missing credentials', client=FakeClient())

    with pytest.raises(ProviderUnavailable) as exc_info:
        provider.extract(tmp_path / 'document.pdf')

    assert str(exc_info.value) == 'missing credentials'
    assert provider.poll_calls == []


@pytest.mark.parametrize(
    ('body', 'expected_error'),
    [
        ({'error': 'bad input'}, 'bad input'),
        ({}, 'None'),
    ],
)
def test_extract_rejects_submission_without_pdf_id(tmp_path, body, expected_error):
    client = FakeClient(post_response=FakeResponse(payload=body))
    provider = FakeProvider(client=client)

    with pytest.raises(ProviderFailed) as exc_info:
        provider.extract(_write_pdf(tmp_path))

    assert str(exc_info.value) == f'Mathpix refused the document: {expected_error}'
    assert provider.poll_calls == []
    assert client.gets == []


@pytest.mark.parametrize(
    ('transport_error', 'expected_message'),
    [
        (httpx.ReadTimeout('slow'), 'Mathpix timed out'),
        (httpx.ConnectError('offline'), 'Mathpix transport error: ConnectError'),
    ],
)
def test_extract_maps_httpx_errors_to_retryable_provider_failed(
    tmp_path, transport_error, expected_message
):
    client = FakeClient(post_error=transport_error)
    provider = FakeProvider(client=client)

    with pytest.raises(ProviderFailed) as exc_info:
        provider.extract(_write_pdf(tmp_path))

    assert str(exc_info.value) == expected_message
    assert exc_info.value.retryable is True


def test_extract_rejects_non_json_lines_payload(tmp_path):
    lines_response = FakeResponse(json_error=ValueError('not json'))
    mmd_response = FakeResponse(status_code=200, text='mmd output')
    client = FakeClient(
        post_response=FakeResponse(payload={'pdf_id': 'abc'}),
        get_responses=[lines_response, mmd_response],
    )
    provider = FakeProvider(client=client)

    with pytest.raises(ProviderFailed) as exc_info:
        provider.extract(_write_pdf(tmp_path))

    assert str(exc_info.value) == 'Mathpix lines.json was not JSON'


def test_extract_normalizes_lines_and_keeps_mmd_when_download_succeeds(tmp_path, monkeypatch):
    lines_payload = {'lines': [{'text': 'x'}]}
    mmd_text = 'mmd output'
    client = FakeClient(
        post_response=FakeResponse(payload={'pdf_id': 123}),
        get_responses=[
            FakeResponse(payload=lines_payload),
            FakeResponse(status_code=200, text=mmd_text),
        ],
    )
    provider = FakeProvider(client=client, status={'status': 'completed', 'num_pages': 2})
    document = FakeDocument()
    normalize_calls = []

    def fake_normalize(payload, *, provider_version):
        normalize_calls.append((payload, provider_version))
        return document

    monkeypatch.setattr(mathpix, 'normalize_lines_json', fake_normalize)

    result = provider.extract(_write_pdf(tmp_path))

    slash = chr(92)
    expected_options = {
        'math_inline_delimiters': [slash + '(', slash + ')'],
        'math_display_delimiters': [slash + '[', slash + ']'],
        'rm_spaces': True,
        'include_page_info': True,
        'include_hyperlinks': True,
    }
    assert result is document
    assert normalize_calls == [(lines_payload, 'test-version')]
    assert document.config == {
        'request_options': expected_options,
        'pdf_id': '123',
        'num_pages': 2,
    }
    assert document.raw_outputs == {'mmd': mmd_text}
    assert provider.poll_calls == [(client, '123')]
    assert client.gets == ['/v3/pdf/123.lines.json', '/v3/pdf/123.mmd']
    assert client.posts[0][0] == '/v3/pdf'
    post_kwargs = client.posts[0][1]
    assert post_kwargs['files']['file'][0] == 'document.pdf'
    assert json.loads(post_kwargs['data']['options_json']) == expected_options


def test_extract_omits_mmd_when_download_fails(tmp_path, monkeypatch):
    lines_payload = {'lines': []}
    client = FakeClient(
        post_response=FakeResponse(payload={'pdf_id': 'abc'}),
        get_responses=[
            FakeResponse(payload=lines_payload),
            FakeResponse(status_code=404, text='not ready'),
        ],
    )
    provider = FakeProvider(client=client)
    document = FakeDocument()

    def fake_normalize(payload, *, provider_version):
        return document

    monkeypatch.setattr(mathpix, 'normalize_lines_json', fake_normalize)

    result = provider.extract(_write_pdf(tmp_path))

    assert result is document
    assert document.raw_outputs == {}
