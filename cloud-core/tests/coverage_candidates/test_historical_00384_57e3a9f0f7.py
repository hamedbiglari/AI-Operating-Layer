from datetime import date

import pytest

from app.integrations.search.base import NotConfiguredSerpProvider, SearchConsoleRow
from app.integrations.search.fixture import (
    FixtureSearchConsoleProvider,
    FixtureSerpProvider,
    get_serp_provider,
)
from app.models.enums import ProviderOutcome, SearchSurface


@pytest.fixture
def fetch_console():
    provider = FixtureSearchConsoleProvider()

    def fetch(**kwargs):
        property_url = kwargs.pop('property_url', 'sc-domain:example.test')
        return provider.fetch(
            property_url=property_url,
            start_date=date(2025, 1, 31),
            end_date=date(2025, 2, 1),
            **kwargs,
        )

    return fetch


@pytest.mark.parametrize(
    ('marker', 'outcome', 'error', 'usable'),
    [
        ('[authrequired]', ProviderOutcome.AUTH_REQUIRED, 'Token expired', False),
        ('[ratelimited]', ProviderOutcome.RATE_LIMITED, 'Quota exceeded', False),
        ('[empty]', ProviderOutcome.SUCCESS, None, True),
    ],
)
def test_console_reports_simulated_outcomes_before_pagination(
    fetch_console, marker, outcome, error, usable
):
    response = fetch_console(
        property_url=f'sc-domain:example.test/{marker}', page_token='page2'
    )

    assert response.outcome is outcome
    assert response.error == error
    assert response.usable is usable
    assert response.rows == []
    assert response.next_page_token is None
    assert response.is_fixture is True
    assert (response.provider_name, response.provider_version) == (
        'fixture_search_console', '1.0'
    )


def test_console_first_page_preserves_row_order_dates_and_missing_metrics(fetch_console):
    response = fetch_console()

    assert response.outcome is ProviderOutcome.SUCCESS
    assert response.error is None
    assert response.is_fixture is True
    assert response.next_page_token == 'page2'
    assert [(row.query, row.market) for row in response.rows] == [
        ('taranjabin benefits', 'US'),
        ('taranjabin benefits', 'GB'),
        ('خواص ترنجبین', 'IR'),
        ('where to buy taranjabin', 'US'),
        ('taranjabin price', 'US'),
    ]
    assert [row.observed_date for row in response.rows] == [
        date(2025, 1, 31),
        date(2025, 1, 31),
        date(2025, 1, 31),
        date(2025, 1, 31),
        date(2025, 2, 1),
    ]
    missing = response.rows[3]
    assert (missing.device, missing.clicks, missing.ctr) == (None, None, None)
    assert (missing.impressions, missing.position) == (210, 11.4)


@pytest.mark.parametrize('limit', [0, 1])
def test_console_first_page_limit_preserves_continuation_token(fetch_console, limit):
    response = fetch_console(limit=limit)

    assert response.outcome is ProviderOutcome.SUCCESS
    assert len(response.rows) == limit
    assert response.rows == fetch_console().rows[:limit]
    assert response.next_page_token == 'page2'


def test_console_follows_continuation_token_to_terminal_page(fetch_console):
    first = fetch_console(limit=1)
    assert first.next_page_token == 'page2'

    second = fetch_console(page_token=first.next_page_token)

    assert second.outcome is ProviderOutcome.SUCCESS
    assert second.error is None
    assert second.next_page_token is None
    assert second.is_fixture is True
    assert (second.provider_name, second.provider_version) == (
        'fixture_search_console', '1.0'
    )
    assert second.rows == [
        SearchConsoleRow(
            query='taranjabin wholesale',
            observed_date=date(2025, 1, 31),
            market='US',
            device='DESKTOP',
            impressions=45,
            clicks=2,
            ctr=0.044,
            position=19.2,
        )
    ]
    assert second.rows[0].query != first.rows[0].query
    assert fetch_console(limit=1) == first


def test_get_serp_provider_resolves_registered_fixture():
    provider = get_serp_provider('fixture_serp')

    assert isinstance(provider, FixtureSerpProvider)
    assert provider is get_serp_provider('fixture_serp')
    assert provider.name == 'fixture_serp'


@pytest.mark.parametrize('name', [None, '', 'unregistered-example-provider'])
def test_get_serp_provider_returns_unconfigured_provider(name):
    provider = get_serp_provider() if name is None else get_serp_provider(name)

    assert isinstance(provider, NotConfiguredSerpProvider)
    response = provider.observe(query='sample query', surface=SearchSurface.GOOGLE_WEB)
    assert response.outcome is ProviderOutcome.NOT_CONFIGURED
    assert response.provider_name == 'not_configured_serp'
    assert response.rows == []
    assert response.error and 'No SERP provider is configured' in response.error
    assert response.usable is False
    assert response.is_fixture is False
