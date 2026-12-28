from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.ingestion.providers import mathpix
from app.ingestion.providers.base import ProviderFailed


@pytest.mark.parametrize(
    ('configured_id', 'configured_key', 'explicit_id', 'explicit_key', 'expected'),
    [
        ('settings-id', 'settings-key', None, None, ('settings-id', 'settings-key')),
        ('settings-id', 'settings-key', 'override-id', None, ('override-id', 'settings-key')),
        ('settings-id', 'settings-key', '', 'override-key', ('settings-id', 'override-key')),
        ('settings-id', 'settings-key', None, '', ('settings-id', '')),
        (None, None, None, None, (None, None)),
    ],
    ids=['settings-secret', 'id-override', 'key-override', 'empty-key', 'unconfigured'],
)
def test_credentials_resolution(
    monkeypatch, configured_id, configured_key, explicit_id, explicit_key, expected
):
    monkeypatch.setattr(
        mathpix,
        'settings',
        SimpleNamespace(
            MATHPIX_APP_ID=configured_id,
            MATHPIX_APP_KEY=SecretStr(configured_key) if configured_key is not None else None,
        ),
    )
    provider = mathpix.MathpixProvider(
        app_id=explicit_id, app_key=explicit_key, base_url='https://mathpix.test', poll_timeout=2
    )

    assert provider._credentials() == expected


@pytest.fixture
def poll_job(monkeypatch):
    def run(responses, *, poll_interval=1):
        elapsed = 0
        events = []
        replies = iter(responses)

        def sleep(seconds):
            nonlocal elapsed
            events.append(('sleep', seconds))
            elapsed += seconds

        def handle(request):
            assert request.method == 'GET'
            assert request.url == httpx.URL('https://mathpix.test/v3/pdf/job-1')
            events.append(('get', elapsed))
            status_code, payload = next(replies)
            return httpx.Response(status_code, json=payload)

        monkeypatch.setattr(mathpix, 'time', SimpleNamespace(monotonic=lambda: elapsed))
        provider = mathpix.MathpixProvider(
            base_url='https://mathpix.test', poll_timeout=2, poll_interval=poll_interval, sleep=sleep
        )
        client = httpx.Client(base_url='https://mathpix.test', transport=httpx.MockTransport(handle))
        return provider, client, events

    return run


@pytest.mark.parametrize(
    'terminal',
    [
        {'status': 'completed', 'num_pages': 3},
        {'status': 'error', 'error': 'bad document'},
    ],
    ids=['completed', 'error'],
)
def test_poll_waits_for_terminal_status_even_at_full_progress(poll_job, terminal):
    provider, client, events = poll_job([(200, {'status': 'split', 'percent_done': 100}), (200, terminal)])

    with client:
        assert provider._poll(client, 'job-1') == terminal

    assert events == [('get', 0), ('sleep', 1), ('get', 1)]


def test_poll_retries_at_exact_deadline_and_times_out_after_it(poll_job):
    provider, client, events = poll_job([
        (200, {'status': 'received'}),
        (200, {'status': 'loaded'}),
        (200, {'status': 'split'}),
        (200, {'status': 'split', 'percent_done': 100}),
    ])

    with client, pytest.raises(ProviderFailed) as exc:
        provider._poll(client, 'job-1')

    assert str(exc.value) == "Mathpix did not finish within 2s (last status 'split')"
    assert exc.value.retryable is True
    assert events == [
        ('get', 0), ('sleep', 1), ('get', 1), ('sleep', 1),
        ('get', 2), ('sleep', 1), ('get', 3),
    ]


@pytest.mark.parametrize(('status_code', 'retryable'), [(401, False), (503, True)])
def test_poll_reports_http_failure_without_echoing_response(poll_job, status_code, retryable):
    provider, client, events = poll_job([(status_code, {'error': 'private response detail'})])

    with client, pytest.raises(ProviderFailed) as exc:
        provider._poll(client, 'job-1')

    assert str(exc.value) == f'Mathpix status returned HTTP {status_code}'
    assert exc.value.retryable is retryable
    assert events == [('get', 0)]
