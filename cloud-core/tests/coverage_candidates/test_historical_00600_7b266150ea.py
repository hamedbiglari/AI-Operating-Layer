import pytest

from app.models.research_federation import ResearchQuestion
from app.services.federated_research_service import _route_about, canonical_title


@pytest.fixture
def question() -> ResearchQuestion:
    return ResearchQuestion(
        subject="Taranjabin",
        compound="Legacy compound",
        compounds=["Mannitol", "Fructose"],
        related_species=["Alhagi persarum", "Alhagi maurorum"],
    )


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        ("direct_subject", "Taranjabin"),
        ("compound_human", "Mannitol / Fructose"),
        ("mechanistic", "Mannitol / Fructose"),
        ("combination", "Mannitol + Fructose"),
        ("indirect_analogous_species", "Alhagi persarum / Alhagi maurorum"),
        ("indirect_taxonomic", "Alhagi persarum / Alhagi maurorum"),
        ("indirect_formulation", "a preparation containing Taranjabin"),
        ("co_occurrence", "Taranjabin and Mannitol / Fructose"),
    ],
)
def test_route_about_describes_the_evidence_focus(question, route, expected):
    assert _route_about(question, route) == expected


@pytest.mark.parametrize("route", ["background", "general", "unrecognized_route"])
def test_route_about_returns_no_label_for_routes_without_a_specific_focus(question, route):
    assert _route_about(question, route) is None


@pytest.mark.parametrize("compounds", [None, []])
def test_route_about_uses_the_legacy_compound_when_the_list_is_empty(question, compounds):
    question.compounds = compounds

    assert _route_about(question, "compound_human") == "Legacy compound"
    assert _route_about(question, "combination") == "Legacy compound"
    assert _route_about(question, "co_occurrence") == "Taranjabin and Legacy compound"


@pytest.mark.parametrize("route", ["compound_human", "mechanistic", "combination"])
def test_route_about_returns_no_label_when_the_compound_is_missing(question, route):
    question.compounds = []
    question.compound = None

    assert _route_about(question, route) is None


@pytest.mark.parametrize("route", ["indirect_analogous_species", "indirect_taxonomic"])
def test_route_about_returns_no_label_when_related_species_are_missing(question, route):
    question.related_species = None

    assert _route_about(question, route) is None


def test_route_about_describes_co_occurrence_without_a_named_compound(question):
    question.compounds = None
    question.compound = None

    assert _route_about(question, "co_occurrence") == "Taranjabin and a compound"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("  Étude:  Mannitol—A Trial, 2024! ", "etude mannitola trial 2024"),
        (None, None),
        ("", None),
        (" !? ", None),
    ],
)
def test_canonical_title_normalizes_or_returns_no_key(title, expected):
    assert canonical_title(title) == expected
