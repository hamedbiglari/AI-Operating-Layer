from uuid import uuid4

import pytest

from app.contracts.commerce import ProductReadModel
from app.models.enums import ProductStatus, SignalState
from app.services.recommendation_policy import score_relevance


@pytest.fixture
def product_factory():
    def make_product(*, name="Taranjabin 500g", brand=None, category=None, knowledge_object_id=None):
        return ProductReadModel(
            id=uuid4(),
            organization_id=uuid4(),
            name=name,
            slug="taranjabin-500g",
            brand=brand,
            category=category,
            origin=None,
            status=ProductStatus.PUBLISHED,
            knowledge_object_id=knowledge_object_id,
        )

    return make_product


def test_no_matching_inputs_returns_neutral_unknown(product_factory):
    result = score_relevance(
        product_factory(brand="Acme", category="Honey"),
        requested_category="Tea",
        requested_brand="Other",
    )

    assert result.score == 0.5
    assert result.state == SignalState.UNKNOWN
    assert result.detail == "No explicit relevance signal matched; treated as neutral, not negative."


@pytest.mark.parametrize(
    ("field", "requested", "expected_score", "detail"),
    [
        ("category", "Honey", 0.65, "category matches 'Honey'"),
        ("brand", "Acme", 0.6, "brand matches 'Acme'"),
    ],
)
def test_category_and_brand_matches_add_their_documented_weights(
    product_factory, field, requested, expected_score, detail
):
    result = score_relevance(
        product_factory(**{field: requested}),
        requested_category=requested if field == "category" else None,
        requested_brand=requested if field == "brand" else None,
    )

    assert result.score == expected_score
    assert result.state == SignalState.ESTABLISHED
    assert result.detail == detail


def test_matching_knowledge_object_adds_weight(product_factory):
    knowledge_id = uuid4()
    result = score_relevance(
        product_factory(knowledge_object_id=knowledge_id),
        requested_category=None,
        requested_brand=None,
        knowledge_object_id=knowledge_id,
    )

    assert result.score == 0.75
    assert result.state == SignalState.ESTABLISHED
    assert result.detail == "linked to the same knowledge object as the request"


@pytest.mark.parametrize(
    ("interest", "name", "brand", "category", "expected_match"),
    [
        ("TARANJABIN", "Taranjabin 500g", None, None, True),
        ("acme", "Product", "Acme Foods", None, True),
        ("honey", "Product", None, "Raw Honey", True),
        ("missing", "Product", "Acme", "Honey", False),
    ],
)
def test_interest_searches_name_brand_and_category_case_insensitively(
    product_factory, interest, name, brand, category, expected_match
):
    result = score_relevance(
        product_factory(name=name, brand=brand, category=category),
        requested_category=None,
        requested_brand=None,
        product_interest=interest,
    )

    if expected_match:
        assert result.score == 0.6
        assert result.state == SignalState.ESTABLISHED
        assert result.detail == f"matches stated interest '{interest}'"
    else:
        assert result.score == 0.5
        assert result.state == SignalState.UNKNOWN


def test_all_relevance_signals_accumulate_and_report_in_signal_order(product_factory):
    knowledge_id = uuid4()
    result = score_relevance(
        product_factory(
            name="Herbal tea",
            brand="Acme",
            category="Tea",
            knowledge_object_id=knowledge_id,
        ),
        requested_category="Tea",
        requested_brand="Acme",
        knowledge_object_id=knowledge_id,
        product_interest="herbal",
    )

    assert result.score == 1.0
    assert result.state == SignalState.ESTABLISHED
    assert result.detail == (
        "linked to the same knowledge object as the request; "
        "category matches 'Tea'; brand matches 'Acme'; "
        "matches stated interest 'herbal'"
    )


def test_score_is_capped_at_one_when_matching_weights_exceed_one(product_factory):
    knowledge_id = uuid4()
    result = score_relevance(
        product_factory(
            name="Tea",
            brand="Acme",
            category="Tea",
            knowledge_object_id=knowledge_id,
        ),
        requested_category="Tea",
        requested_brand="Acme",
        knowledge_object_id=knowledge_id,
        product_interest="tea",
    )

    assert result.score == 1.0
    assert result.state == SignalState.ESTABLISHED
    assert result.detail.count(";") == 3
