import pytest

from app.integrations.visibility.base import NotConfiguredVisibilityProvider
from app.integrations.visibility.fixture import FixtureVisibilityProvider, get_provider


def test_get_provider_returns_registered_fixture_provider():
    provider = get_provider("fixture")

    assert isinstance(provider, FixtureVisibilityProvider)
    assert provider.name == "fixture"


@pytest.mark.parametrize("name", [None, "", "missing", "typo"])
def test_get_provider_returns_not_configured_provider_for_missing_name(name):
    provider = get_provider(name)

    assert isinstance(provider, NotConfiguredVisibilityProvider)
