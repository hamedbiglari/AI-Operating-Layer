import httpx
import pytest

from app.core.config import settings
from app.integrations.llm.openai import OpenAIAdapter


BASE_URL = 'https://models.example.invalid'
API_KEY = 'synthetic-probe-key'


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.setattr(settings, 'OPENAI_API_BASE_URL', BASE_URL + '/')
    monkeypatch.setattr(settings, 'OPENAI_API_KEY', None)
    monkeypatch.setattr(settings, 'AI_PROVIDER_TIMEOUT_SECONDS', 2.5)

    def run(outcome, *, api_key=API_KEY):
        requests = []

        def handle(request):
            requests.append(request)
            if isinstance(outcome, type) and issubclass(outcome, httpx.HTTPError):
                raise outcome('synthetic transport detail', request=request)
            return outcome

        adapter = OpenAIAdapter(transport=httpx.MockTransport(handle), api_key=api_key)
        result = adapter.test_connection()
        return result, requests

    return run


def assert_model_listing_request(requests):
    request, = requests
    assert request.method == 'GET'
    assert str(request.url) == BASE_URL + '/v1/models'
    assert request.headers['Authorization'] == f'Bearer {API_KEY}'
    assert request.content == b''
    assert request.extensions['timeout']['read'] == 2.5


@pytest.mark.parametrize(
    ('error_type', 'expected_message'),
    [
        pytest.param(httpx.ReadTimeout, 'Provider request timed out', id='timeout'),
        pytest.param(httpx.ConnectError, 'Network error (ConnectError)', id='connect-error'),
    ],
)
def test_connection_reports_transport_failures(probe, error_type, expected_message):
    result, requests = probe(error_type)

    assert result == ('FAIL', None, expected_message)
    assert_model_listing_request(requests)


def test_connection_reports_unreadable_success_response_as_partial(probe):
    response = httpx.Response(200, content=b'synthetic non-JSON response')

    result, requests = probe(response)

    assert result == ('PARTIAL', 200, 'Authenticated, but the model list was unreadable')
    assert_model_listing_request(requests)


def test_connection_counts_models_without_invoking_them(probe):
    response = httpx.Response(200, json={'data': [{'id': 'model-a'}, {'id': 'model-b'}]})

    result, requests = probe(response)

    assert result == ('PASS', 200, 'Authenticated; 2 models listed')
    assert_model_listing_request(requests)


def test_connection_reports_rejected_credential(probe):
    response = httpx.Response(401, json={'error': 'synthetic rejection detail'})

    result, requests = probe(response)

    assert result == ('FAIL', 401, 'Provider answered HTTP 401')
    assert_model_listing_request(requests)


def test_connection_blocks_missing_credential_before_transport(probe):
    result, requests = probe(httpx.Response(200), api_key=None)

    assert result == ('BLOCKED_EXTERNAL_DEPENDENCY', None, 'No credential configured')
    assert requests == []
