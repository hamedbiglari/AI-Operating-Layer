"""Database integration regressions for research saturation (ADR-109)."""

from uuid import UUID

import pytest

from app.models.research_dependency import ResearchIteration
from app.models.research_federation import ResearchQuestion
from app.services import federated_research_service as service
from tests.test_federated_research import providers


@pytest.mark.parametrize(
    ("max_iterations", "new_counts", "expected_reason"),
    [
        pytest.param(1, (5,), "user_limit_reached", id="iteration-limit-takes-precedence"),
        pytest.param(12, (1, 1), "low_marginal_yield", id="two-low-yield-rounds"),
        pytest.param(12, (1, 2), "query_variants_exhausted", id="yield-at-threshold"),
    ],
)
def test_saturation_reports_reason_from_recorded_rounds(
    db_session, register_org, max_iterations, new_counts, expected_reason
):
    org = register_org()
    organization_id = UUID(org["organization"]["id"])
    question = ResearchQuestion(
        organization_id=organization_id,
        subject="Manna",
        question_text="What effects have been reported for manna?",
        max_iterations=max_iterations,
    )
    db_session.add(question)
    db_session.flush()

    expected_rounds = []
    for iteration, new_sources in enumerate(new_counts, start=1):
        duplicates = 10 - new_sources
        db_session.add(
            ResearchIteration(
                organization_id=organization_id,
                research_question_id=question.id,
                iteration=iteration,
                route="direct_subject",
                sources_seen=10,
                new_sources=new_sources,
                duplicate_sources=duplicates,
                providers_ok=1,
                providers_failed=0,
            )
        )
        expected_rounds.append(
            {
                "iteration": iteration,
                "route": "direct_subject",
                "seen": 10,
                "new": new_sources,
                "duplicates": duplicates,
            }
        )
    db_session.flush()

    result = service.saturation(
        db_session, organization_id=organization_id, question_id=question.id
    )

    assert result["research_question_id"] == str(question.id)
    assert result["reason"] == expected_reason
    assert result["saturated"] is True
    assert result["iterations_run"] == len(new_counts)
    assert result["max_iterations"] == max_iterations
    assert result["routes_run"] == ["direct_subject"]
    assert result["routes_not_yet_run"] == []
    assert result["new_sources_per_round"] == expected_rounds
    assert result["declared_at"] is None
    assert "operational stopping condition over the configured providers" in result["note"]


def test_find_more_broadens_search_and_records_another_iteration(
    client, db_session, funded_register_org, providers
):
    org = funded_register_org()
    headers = org["headers"]
    organization_id = UUID(org["organization"]["id"])
    questions_url = "/api/v1/research/questions"
    created = client.post(
        questions_url,
        headers=headers,
        json={"subject": "Manna", "outcome": "response", "population": "adult"},
    )
    assert created.status_code == 201, created.text
    question = created.json()
    question_id = UUID(question["research_question_id"])
    initial_query = question["routes"]["direct_subject"]["query"]
    assert set(initial_query.split(" AND ")) == {"Manna", "response", "adult"}

    before = service.saturation(
        db_session, organization_id=organization_id, question_id=question_id
    )
    assert before["iterations_run"] == 1

    response = client.post(
        f"{questions_url}/{question_id}/find-more",
        headers=headers,
        json={"route": "direct_subject", "extra_terms": ["Alhagi manna"]},
    )
    assert response.status_code == 201, response.text
    assert response.json()["query"] == '(Manna OR "Alhagi manna") AND response'

    after = service.saturation(
        db_session, organization_id=organization_id, question_id=question_id
    )
    assert after["iterations_run"] == before["iterations_run"] + 1
    assert after["new_sources_per_round"][:-1] == before["new_sources_per_round"]
    assert after["new_sources_per_round"][-1]["iteration"] == 2
    assert after["new_sources_per_round"][-1]["route"] == "direct_subject"
