import pytest

from app.integrations.search.base import (
    NotConfiguredSerpProvider,
    SearchProviderResponse,
)
from app.models.enums import ProviderOutcome, SearchSurface


@pytest.mark.parametrize(
    ("surface", "options"),
    [
        pytest.param(SearchSurface.GOOGLE_WEB, {}, id="default-options"),
        pytest.param(
            SearchSurface.BING_WEB,
            {"market": "US", "language": "en", "depth": 20},
            id="explicit-options",
        ),
    ],
)
def test_unconfigured_serp_observation_reports_missing_configuration(surface, options):
    provider = NotConfiguredSerpProvider()

    response = provider.observe(query="example query", surface=surface, **options)

    assert isinstance(response, SearchProviderResponse)
    assert response.outcome is ProviderOutcome.NOT_CONFIGURED
    assert response.usable is False
    assert response.rows == []
    assert response.provider_name == provider.name
    assert response.provider_version == provider.version
    assert response.error is not None
    assert "No SERP provider is configured" in response.error
    assert "No result page was observed" in response.error
