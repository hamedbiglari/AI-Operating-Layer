from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.ai_routing_service import Candidate, _hard_blocks


@pytest.fixture
def candidate():
    account = SimpleNamespace(
        id="account-1",
        enabled=True,
        credential_ciphertext="encrypted-credential",
    )
    provider = SimpleNamespace(adapter_key="known-adapter", name="Example")
    return Candidate(step=SimpleNamespace(), account=account, provider=provider)


def test_hard_blocks_allows_enabled_credentialed_account_with_adapter(candidate):
    with patch("app.services.ai_routing_service.adapter_class", return_value=object()):
        assert _hard_blocks(candidate, excluded=set()) is None


def test_hard_blocks_returns_policy_reason_for_forbidden_account(candidate):
    with patch("app.services.ai_routing_service.adapter_class") as adapter_class:
        reason = _hard_blocks(candidate, excluded=set(), forbidden={candidate.account.id})

    assert reason == "not allowed for background processing by the tenant's policy (connected is not enabled)"
    adapter_class.assert_not_called()


@pytest.mark.parametrize(
    ("change", "excluded", "forbidden", "expected"),
    [
        (None, {"account-1"}, None, "stopped earlier in this job"),
        ({"enabled": False}, set(), None, "account disabled"),
        ({"credential_ciphertext": None}, set(), None, "no credential stored"),
    ],
)
def test_hard_blocks_returns_account_and_job_exclusion_reasons(
    candidate, change, excluded, forbidden, expected
):
    if change:
        for attribute, value in change.items():
            setattr(candidate.account, attribute, value)

    with patch("app.services.ai_routing_service.adapter_class") as adapter_class:
        assert _hard_blocks(candidate, excluded=excluded, forbidden=forbidden) == expected

    adapter_class.assert_not_called()


def test_hard_blocks_reports_provider_without_registered_adapter(candidate):
    with patch("app.services.ai_routing_service.adapter_class", return_value=None) as adapter_class:
        reason = _hard_blocks(candidate, excluded=set())

    assert reason == "no adapter implemented for provider 'Example'"
    adapter_class.assert_called_once_with("known-adapter")
