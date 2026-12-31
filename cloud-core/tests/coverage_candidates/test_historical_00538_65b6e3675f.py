import httpx
import pytest
from pydantic import SecretStr

from app.integrations.research import scholarly


@pytest.fixture
def offline_http(monkeypatch):
    monkeypatch.setattr(scholarly.settings, 'RESEARCH_CONTACT_EMAIL', None)
    monkeypatch.setattr(scholarly.settings, 'NCBI_API_KEY', None)
    requests = []

    def transport(*replies):
        def handle(request):
            index = len(requests)
            requests.append(request)
            assert index < len(replies), f'Unexpected request: {request.method} {request.url}'
            reply = replies[index]
            if isinstance(reply, type) and issubclass(reply, httpx.HTTPError):
                raise reply('synthetic transport failure', request=request)
            return reply

        return httpx.MockTransport(handle)

    return transport, requests


def test_get_returns_decoded_json_and_forwards_parameters(offline_http):
    transport, requests = offline_http
    payload = {'message': {'items': [{'DOI': '10.1000/example'}]}}
    provider = scholarly.CrossrefProvider(transport(httpx.Response(200, json=payload)))

    with provider._client() as client:
        result = provider._get(client, f'{scholarly.CROSSREF}/works', {'rows': 1, 'query.bibliographic': 'salt & water'})

    assert result == payload
    request, = requests
    assert request.method == 'GET'
    assert request.url.host == 'api.crossref.org'
    assert request.url.path == '/works'
    assert dict(request.url.params) == {'rows': '1', 'query.bibliographic': 'salt & water'}


@pytest.mark.parametrize(
    ('reply', 'message'),
    [
        (httpx.Response(200, content=b'{"message":'), 'invalid JSON'),
        (httpx.Response(200, content=b''), 'invalid JSON'),
        (httpx.Response(429, content=b'not JSON'), 'HTTP 429'),
        (httpx.Response(302, headers={'Location': '/redirected'}), 'HTTP 302'),
        (httpx.ReadTimeout, 'ReadTimeout'),
    ],
    ids=['malformed-json', 'empty-body', 'rate-limited', 'redirect', 'timeout'],
)
def test_get_translates_upstream_failures(offline_http, reply, message):
    transport, requests = offline_http
    provider = scholarly.CrossrefProvider(transport(reply))

    with provider._client() as client:
        with pytest.raises(scholarly.ProviderUnavailable) as exc:
            provider._get(client, f'{scholarly.CROSSREF}/works', {})

    assert str(exc.value) == message
    assert len(requests) == 1


def test_get_rejects_unlisted_host_before_transport(offline_http):
    transport, requests = offline_http
    provider = scholarly.CrossrefProvider(transport())

    with provider._client() as client:
        with pytest.raises(scholarly.ProviderUnavailable, match=r'^host not allowed: unlisted\.example$'):
            provider._get(client, 'https://unlisted.example/works', {})

    assert requests == []


@pytest.mark.parametrize('api_key', [None, 'fixture-only-ncbi-key'], ids=['anonymous', 'configured'])
def test_pubmed_search_carries_configuration_through_both_requests(offline_http, monkeypatch, api_key):
    transport, requests = offline_http
    if api_key is not None:
        monkeypatch.setattr(scholarly.settings, 'NCBI_API_KEY', SecretStr(api_key))
    provider = scholarly.PubMedProvider(transport(
        httpx.Response(200, json={'esearchresult': {'idlist': ['111', '222']}}),
        httpx.Response(200, json={'result': {
            'uids': ['222', '111'],
            '111': {
                'title': '<b>Salt</b> &amp; water',
                'fulljournalname': 'Example Journal',
                'source': 'Ex J',
                'pubdate': '2019 Mar',
                'articleids': [
                    {'idtype': 'doi', 'value': 'https://doi.org/10.1000/ABC'},
                    {'idtype': 'pmc', 'value': 'PMC111'},
                ],
            },
            '222': {'title': 'Second record', 'source': 'Fallback Journal'},
        }}),
    ))

    records = provider.search('salt AND water', limit=2)

    shared = {'db': 'pubmed', 'retmode': 'json'}
    if api_key is not None:
        shared['api_key'] = api_key
    assert [(req.method, req.url.host, req.url.path, dict(req.url.params)) for req in requests] == [
        ('GET', 'eutils.ncbi.nlm.nih.gov', '/entrez/eutils/esearch.fcgi',
         {**shared, 'term': 'salt AND water', 'retmax': '2'}),
        ('GET', 'eutils.ncbi.nlm.nih.gov', '/entrez/eutils/esummary.fcgi',
         {**shared, 'id': '111,222'}),
    ]
    assert records == [
        scholarly.ScholarlyRecord(provider='pubmed', external_id='222', pmid='222',
                                  title='Second record', journal='Fallback Journal'),
        scholarly.ScholarlyRecord(provider='pubmed', external_id='111', pmid='111',
                                  title='Salt & water', doi='10.1000/abc', pmcid='PMC111',
                                  journal='Example Journal', year='2019'),
    ]


def test_pubmed_search_stops_when_esearch_returns_no_ids(offline_http):
    transport, requests = offline_http
    provider = scholarly.PubMedProvider(transport(
        httpx.Response(200, json={'esearchresult': {'idlist': []}}),
    ))

    assert provider.search('no matching records') == []
    request, = requests
    assert request.url.path == '/entrez/eutils/esearch.fcgi'
    assert dict(request.url.params) == {
        'db': 'pubmed', 'retmode': 'json', 'term': 'no matching records', 'retmax': '20',
    }


def test_crossref_search_maps_metadata_and_handles_missing_year(offline_http):
    transport, requests = offline_http
    provider = scholarly.CrossrefProvider(transport(httpx.Response(200, json={'message': {'items': [
        {
            'DOI': '10.1000/ABC',
            'title': ['<b>Salt</b> &amp; water'],
            'abstract': '<jats:p>Example abstract.</jats:p>',
            'publisher': 'Example Press',
            'container-title': ['Example Journal'],
            'issued': {'date-parts': [[2019, 3]]},
            'URL': 'https://doi.org/10.1000/abc',
            'link': [{'URL': 'https://publisher.example/abc'}],
            'license': [{'URL': 'https://publisher.example/license'}],
        },
        {
            'title': ['Undated'],
            'issued': {'date-parts': [[None]]},
            'link': [{}, {'URL': 'https://publisher.example/undated'}],
        },
        {'issued': {'date-parts': [[]]}},
    ]}})))

    records = provider.search('(\"salt water\" OR brine) AND osmosis', limit=3)

    request, = requests
    assert request.method == 'GET'
    assert request.url.host == 'api.crossref.org'
    assert request.url.path == '/works'
    assert dict(request.url.params) == {'query.bibliographic': 'salt water brine osmosis', 'rows': '3'}
    assert records == [
        scholarly.ScholarlyRecord(
            provider='crossref', external_id='10.1000/ABC', title='Salt & water',
            doi='10.1000/abc', abstract='Example abstract.', publisher='Example Press',
            journal='Example Journal', year='2019', landing_url='https://doi.org/10.1000/abc',
            license='https://publisher.example/license',
        ),
        scholarly.ScholarlyRecord(
            provider='crossref', external_id=None, title='Undated',
            landing_url='https://publisher.example/undated',
        ),
        scholarly.ScholarlyRecord(provider='crossref', external_id=None, title=None),
    ]
