import pytest

from app.integrations.visibility.fixture import FixtureVisibilityProvider
from app.integrations.visibility.base import ProbeSignals
from app.models.enums import ProviderOutcome, SignalPresence, VisibilityPlatform


@pytest.fixture
def provider():
    return FixtureVisibilityProvider()


@pytest.fixture
def platform():
    return next(iter(VisibilityPlatform))


@pytest.mark.parametrize(
    ("marker", "outcome", "error"),
    [
        ("[unavailable]", ProviderOutcome.UNAVAILABLE, "Provider unavailable"),
        ("[ratelimited]", ProviderOutcome.RATE_LIMITED, "Rate limited"),
        ("[failed]", ProviderOutcome.FAILED, "Upstream error"),
    ],
)
def test_probe_reports_marked_provider_failures_without_findings(provider, platform, marker, outcome, error):
    prompt = f"Please check {marker.upper()} now"

    result = provider.probe(platform=platform, prompt=prompt)

    assert result.outcome is outcome
    assert result.platform is platform
    assert result.prompt == prompt
    assert result.error == error
    assert result.signals == ProbeSignals()
    assert result.is_fixture is True
    assert result.usable is False


def test_probe_reports_absence_as_successful_checked_negative(provider, platform):
    prompt = "[ABSENT]"

    result = provider.probe(platform=platform, prompt=prompt)

    assert result.outcome is ProviderOutcome.SUCCESS
    assert result.signals == ProbeSignals(
        mentioned=SignalPresence.ABSENT,
        cited=SignalPresence.ABSENT,
        recommended=SignalPresence.ABSENT,
        url_present=SignalPresence.ABSENT,
    )
    assert result.response_text == "No mention of the brand."
    assert result.platform_model == "fixture-model-1"
    assert (result.estimated_cost, result.actual_cost) == (0.01, 0.008)
    assert result.is_fixture is True
    assert result.usable is True


def test_probe_marks_partial_unexamined_signals_as_not_checked(provider, platform):
    result = provider.probe(platform=platform, prompt="[partial]")

    assert result.outcome is ProviderOutcome.PARTIAL
    assert result.signals == ProbeSignals(mentioned=SignalPresence.PRESENT)
    assert result.signals.cited is SignalPresence.NOT_CHECKED
    assert result.response_text == "Partial answer."
    assert result.actual_cost == 0.004
    assert result.is_fixture is True
    assert result.usable is True


def test_probe_default_success_uses_target_brand_and_expected_signals(provider, platform):
    result = provider.probe(
        platform=platform,
        prompt="ordinary prompt",
        target_brand="Example Brand",
        target_domain="example.test",
        market="US",
        language="en",
    )

    assert result.outcome is ProviderOutcome.SUCCESS
    assert result.signals == ProbeSignals(
        mentioned=SignalPresence.PRESENT,
        cited=SignalPresence.PRESENT,
        recommended=SignalPresence.ABSENT,
        product_present=SignalPresence.PRESENT,
        url_present=SignalPresence.PRESENT,
    )
    assert result.response_text == "Example Brand is discussed and cited."
    assert result.platform_model == "fixture-model-1"
    assert (result.estimated_cost, result.actual_cost) == (0.01, 0.009)
    assert result.is_fixture is True
    assert result.usable is True


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("ordinary prompt", 0.01),
        ("[UNKNOWNCOST]", None),
    ],
)
def test_estimate_cost_distinguishes_known_and_unknown_cost(provider, platform, prompt, expected):
    assert provider.estimate_cost(platform=platform, prompt=prompt) == expected
