import pytest

from app.integrations.research.base import (
    NotConfiguredResearchProvider,
    ResearchOutcomeStatus,
)


def test_not_configured_provider_run_returns_not_configured_outcome():
    provider = NotConfiguredResearchProvider()

    outcome = provider.run(task_type="literature_review", query="climate adaptation")

    assert outcome.status is ResearchOutcomeStatus.NOT_CONFIGURED
    assert "literature_review" in outcome.summary
    assert "Implement ResearchProvider" in outcome.summary
    assert outcome.references == []
    assert outcome.raw is None
