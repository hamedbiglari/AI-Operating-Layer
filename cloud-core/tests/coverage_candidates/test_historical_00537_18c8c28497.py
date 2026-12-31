from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.integrations.research.base import ResearchOutcomeStatus
from app.integrations.research.federated import FederatedResearchProvider


@pytest.mark.parametrize(
    ("private_results", "source_ids", "expected_status", "expected_reference_count"),
    [
        ([{"id": "private-result"}], [], ResearchOutcomeStatus.RESULT_FOUND, 0),
        ([], [], ResearchOutcomeStatus.NO_RESULT_FOUND, 0),
        ([], [str(uuid4())], ResearchOutcomeStatus.RESULT_FOUND, 1),
    ],
)
def test_successful_provider_run_classifies_discovery_results(
    monkeypatch, private_results, source_ids, expected_status, expected_reference_count
):
    """Successful runs with private results take precedence over the empty source list."""
    from app.services import federated_research_service

    discovery = {
        "providers": [{"provider": "crossref", "status": "ok"}],
        "private_results": private_results,
        "source_ids": source_ids,
        "unique_sources": len(source_ids),
        "new_sources": len(source_ids),
        "merged_duplicates": 0,
    }
    calls = []

    def discover(db, **kwargs):
        calls.append((db, kwargs))
        return discovery

    monkeypatch.setattr(federated_research_service, "discover", discover)
    db = object()
    organization_id = uuid4()
    task = SimpleNamespace(id=uuid4())
    provider = FederatedResearchProvider(db, organization_id=organization_id, task=task)

    outcome = provider.run(task_type="web_search", query="  AND study results  ")

    assert outcome.status is expected_status
    assert len(outcome.references) == expected_reference_count
    assert calls == [
        (
            db,
            {
                "organization_id": organization_id,
                "research_task": task,
                "query_text": "study results",
                "mode": "single",
                "route": "general",
                "providers": None,
                "limit": 20,
            },
        )
    ]
    if private_results:
        assert "private result(s)" in outcome.summary
        assert "Review is required" in outcome.summary
    elif source_ids:
        assert outcome.references[0].reference_id == source_ids[0]
        assert "Metadata and abstracts only" in outcome.summary
        assert "no evidence or claim was created" in outcome.summary
    else:
        assert "none had a record" in outcome.summary
