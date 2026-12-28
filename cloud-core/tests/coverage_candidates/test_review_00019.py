'''Database regressions for durable web-search execution.'''

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.integrations.web_search.brave import BraveSearchError, BraveSearchPage
from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.services import knowledge_web_search_service as search


@pytest.fixture
def make_run(client, db_session, register_org):
    headers = register_org()['headers']
    response = client.post('/api/v1/knowledge', headers=headers, json={
        'canonical_name': 'Coffee chemistry', 'object_type': 'topic',
    })
    assert response.status_code == 201, response.text
    knowledge = db_session.get(search.KnowledgeObject, UUID(response.json()['id']))

    def create(*, queries=('first', 'second'), depth=3, options=None, **fields):
        run = KnowledgeWebSearchRun(
            organization_id=knowledge.organization_id,
            owner_user_id=knowledge.owner_user_id,
            knowledge_object_id=knowledge.id,
            mode='manual_update', provider='brave', queries=list(queries),
            requested_depth=depth, refresh_options=options or {}, **fields,
        )
        db_session.add(run)
        db_session.flush()
        return run

    return create, headers


@pytest.fixture
def stub_provider(monkeypatch):
    def install(pages, *, max_offset=9):
        calls = []

        class Provider:
            name = 'brave'
            version = 'fixture-v1'

            def __init__(self, _key):
                self.max_offset = max_offset

            def search(self, *, query, offset, count, country, search_lang):
                calls.append((query, offset, count, country, search_lang))
                response = pages[query, offset]
                if isinstance(response, BraveSearchError):
                    raise response
                return response

        monkeypatch.setattr(search, '_decrypt_provider_key', lambda *_: 'fixture-key')
        monkeypatch.setattr(search, 'BraveSearchProvider', Provider)
        return calls

    return install


def result_rows(db, run):
    return db.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.run_id == run.id,
    )).all()


def item(url, position=1, **fields):
    return {'url': url, 'position': position, **fields}


def test_execute_run_stops_before_search_when_schedule_is_missing(db_session, make_run, stub_provider):
    create, _ = make_run
    run = create(options={'schedule_id': str(uuid4()), 'max_provider_requests_per_run': 2})
    calls = stub_provider({})

    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'failed', 'result_count': 0, 'errors': 1,
    }
    db_session.refresh(run)
    assert calls == []
    assert result_rows(db_session, run) == []
    assert run.error_kind == 'schedule_stopped'
    assert run.error_message == 'The owner paused or cancelled this scheduled discovery.'
    assert run.completed_at is not None
    assert run.discovery_metadata['limitations'] == [run.error_message]
    assert run.discovery_metadata['provider_requests_used'] == 0
    assert run.discovery_metadata['discovery_complete'] is False
    assert [(entry['query'], entry['pages_retrieved']) for entry in run.discovery_metadata['queries']] == [('first', 0)]


@pytest.mark.parametrize('kind, continues', [
    ('auth_failed', False), ('rate_limited', False), ('unavailable', True),
])
def test_execute_run_continues_only_after_query_local_provider_error(
    db_session, make_run, stub_provider, kind, continues,
):
    create, _ = make_run
    run = create(depth=1)
    url = 'https://docs.example.test/recovered'
    calls = stub_provider({
        ('first', 0): BraveSearchError('fixture provider failure', kind=kind),
        ('second', 0): BraveSearchPage([item(url)], False),
    })

    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'partial' if continues else 'failed',
        'result_count': int(continues), 'errors': 1,
    }
    db_session.refresh(run)
    expected_queries = ['first', 'second'] if continues else ['first']
    assert [call[0] for call in calls] == expected_queries
    assert [entry['query'] for entry in run.discovery_metadata['queries']] == expected_queries
    assert [row.url for row in result_rows(db_session, run)] == ([url] if continues else [])
    assert run.error_kind == kind
    assert run.error_message == 'fixture provider failure'
    assert run.completed_at is not None
    assert run.discovery_metadata['discovery_complete'] is False


def test_execute_run_filters_invalid_urls_and_merges_duplicate_hits(db_session, make_run, stub_provider):
    create, _ = make_run
    run = create(depth=2)
    url = 'https://docs.example.test/paper'
    calls = stub_provider({
        ('first', 0): BraveSearchPage([
            item('ftp://docs.example.test/paper'), item('https://:8443/no-host'),
        ], True),
        ('first', 1): BraveSearchPage([
            item('https://docs.example.test:invalid/paper'),
            item(url + '#first', 6, title='First title', snippet='First excerpt'),
        ], True),
        ('first', 2): BraveSearchPage([item(url + '#same-query', 1)], True),
        ('second', 0): BraveSearchPage([
            item('https://DOCS.example.test:443/paper#second', 2, page_age='2026-01-01'),
            item(url + '#later', 3, page_age='2026-02-01'),
        ], False),
    })

    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'completed', 'result_count': 1, 'errors': 0,
    }
    db_session.refresh(run)
    assert calls == [
        ('first', 0, 2, 'US', 'en'), ('first', 1, 2, 'US', 'en'),
        ('first', 2, 2, 'US', 'en'), ('second', 0, 2, 'US', 'en'),
    ]
    (row,) = result_rows(db_session, run)
    assert row.url == url + '#first'
    assert row.normalized_url == url
    assert row.url_hash == sha256(url.encode()).hexdigest()
    assert (row.position, row.title, row.snippet, row.page_age) == (2, 'First title', 'First excerpt', '2026-01-01')
    assert row.matched_queries == [{'query': 'first', 'position': 26}, {'query': 'second', 'position': 2}]
    assert row.comparison_state == 'new'
    assert [(entry['pages_retrieved'], entry['results_retrieved']) for entry in run.discovery_metadata['queries']] == [(3, 2), (1, 2)]
    assert run.discovery_metadata['provider_version'] == 'fixture-v1'
    assert run.discovery_metadata['discovery_complete'] is True


def test_execute_run_persists_comparison_counts(client, db_session, make_run, stub_provider):
    create, headers = make_run
    urls = {key: f'https://docs.example.test/{key}' for key in ('changed', 'seen', 'saved', 'new')}
    response = client.post('/api/v1/sources', headers=headers, json={
        'source_type': 'website', 'title': 'Saved paper', 'url': urls['saved'],
    })
    assert response.status_code == 201, response.text
    saved_id = UUID(response.json()['id'])
    prior = create(status='completed')
    for key in ('changed', 'seen'):
        url = urls[key]
        db_session.add(KnowledgeWebSearchResult(
            organization_id=prior.organization_id, run_id=prior.id, url=url,
            normalized_url=url, url_hash=sha256(url.encode()).hexdigest(),
            title='Original title', position=1, comparison_state='new',
        ))
    db_session.flush()
    run = create(queries=('first',), depth=4)
    stub_provider({('first', 0): BraveSearchPage([
        item(urls['changed'], 1, title='Revised title'),
        item(urls['seen'], 2, title='Original title'),
        item(urls['saved'], 3), item(urls['new'], 4),
    ], False)})

    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'completed', 'result_count': 4, 'errors': 0,
    }
    db_session.refresh(run)
    rows = {row.url: row for row in result_rows(db_session, run)}
    assert {url: row.comparison_state for url, row in rows.items()} == {
        urls['changed']: 'changed', urls['seen']: 'previously_seen',
        urls['saved']: 'already_saved', urls['new']: 'new',
    }
    assert rows[urls['saved']].source_id == saved_id
    assert (run.new_result_count, run.previously_seen_count, run.changed_result_count, run.already_saved_count) == (1, 1, 1, 1)


@pytest.mark.parametrize('limit_kind', ['provider_limit', 'provider_request_budget'])
def test_execute_run_persists_partial_results_when_limits_stop_search(
    db_session, make_run, stub_provider, limit_kind,
):
    create, _ = make_run
    budgeted = limit_kind == 'provider_request_budget'
    run = create(depth=3, options={'max_provider_requests_per_run': 1} if budgeted else {})
    url = 'https://docs.example.test/paper'
    calls = stub_provider({
        ('first', 0): BraveSearchPage([item(url)], True),
        ('second', 0): BraveSearchPage([], False),
    }, max_offset=9 if budgeted else 0)

    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'partial', 'result_count': 1, 'errors': 1,
    }
    db_session.refresh(run)
    assert run.error_kind == limit_kind
    assert [row.url for row in result_rows(db_session, run)] == [url]
    assert [call[:2] for call in calls] == ([('first', 0)] if budgeted else [('first', 0), ('second', 0)])
    assert run.discovery_metadata['complete_within_provider_limits'] is budgeted
    assert run.discovery_metadata['discovery_complete'] is False
    if budgeted:
        assert run.refresh_options['provider_requests_used'] == 1
    else:
        assert run.discovery_metadata['queries'][0]['provider_limit_reached'] is True


def test_execute_run_persists_missing_credential_failure_and_respects_worker_claims(
    db_session, make_run, monkeypatch,
):
    create, _ = make_run

    def unexpected_provider(_key):
        pytest.fail('A provider must not be constructed for these runs')

    monkeypatch.setattr(search, 'BraveSearchProvider', unexpected_provider)
    run = create()
    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'failed', 'reason': 'credential_unavailable',
    }
    db_session.refresh(run)
    assert run.status == 'failed'
    assert run.completed_at is not None
    assert run.error_kind == 'credential_unavailable'
    assert search.execute_run(db_session, run_id=run.id)['reason'] == 'search session already completed'
    assert search.execute_run(db_session, run_id=uuid4())['reason'] == 'search session not found'
    live = create(status='running', started_at=datetime.now(timezone.utc))
    started_at = live.started_at
    assert search.execute_run(db_session, run_id=live.id)['reason'] == 'search session already has a worker'
    db_session.refresh(live)
    assert (live.status, live.started_at, live.completed_at) == ('running', started_at, None)


def test_execute_run_links_each_already_saved_source(client, db_session, make_run, stub_provider):
    create, headers = make_run
    urls = [f'https://docs.example.test/saved-{index}' for index in range(2)]
    source_ids = []
    for index, url in enumerate(urls):
        response = client.post('/api/v1/sources', headers=headers, json={
            'source_type': 'website', 'title': f'Saved paper {index}', 'url': url,
        })
        assert response.status_code == 201, response.text
        source_ids.append(UUID(response.json()['id']))

    run = create(queries=('first',), depth=2)
    calls = stub_provider({('first', 0): BraveSearchPage([
        item(urls[0], 1), item(urls[1], 2),
    ], False)})

    assert search.execute_run(db_session, run_id=run.id) == {
        'status': 'completed', 'result_count': 2, 'errors': 0,
    }
    db_session.refresh(run)
    assert calls == [('first', 0, 2, 'US', 'en')]
    rows = {row.url: row for row in result_rows(db_session, run)}
    assert set(rows) == set(urls)
    assert [rows[url].source_id for url in urls] == source_ids
    assert {row.comparison_state for row in rows.values()} == {'already_saved'}
    assert run.already_saved_count == 2
    assert run.new_result_count == 0
