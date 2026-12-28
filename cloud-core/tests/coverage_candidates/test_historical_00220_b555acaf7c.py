from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.contracts.commerce import OfferReadModel, ProductEvidenceSummary, TrustSummary
from app.models.enums import (
    NeedLevel,
    OfferAvailability,
    RecommendationStatus,
    ResponseMode,
    SignalState,
    TrustType,
)
from app.services import recommendation_policy as policy


PRODUCT_ID = UUID(int=1)


@pytest.mark.parametrize(
    'counts, score, state, detail',
    [
        (None, 0.5, SignalState.UNKNOWN, 'No trust record yet'),
        ({}, 0.5, SignalState.UNKNOWN, 'No trust record yet'),
        ({'pending_review': 2}, 0.5, SignalState.UNKNOWN, 'none are verified yet'),
        ({'rejected': 2}, 0.1, SignalState.NEGATIVE, '2 trust assertion(s) were reviewed and rejected'),
        ({'verified': 1, 'rejected': 2}, 0.4, SignalState.CONFLICTING, '1 verified and 2 rejected'),
    ],
)
def test_trust_distinguishes_record_states(counts, score, state, detail):
    summary = None if counts is None else TrustSummary(subject_id=PRODUCT_ID, **counts)

    result = policy.score_trust(summary, need=NeedLevel.NORMAL)

    assert result.score == pytest.approx(score)
    assert result.state is state
    assert detail in result.detail


@pytest.mark.parametrize(
    'verified, score, state',
    [(1, 0.7, SignalState.PARTIAL), (2, 0.8, SignalState.ESTABLISHED)],
)
@pytest.mark.parametrize('need', [NeedLevel.NORMAL, NeedLevel.HIGH])
def test_trust_verification_boundary(verified, score, state, need):
    summary = TrustSummary(subject_id=PRODUCT_ID, verified=verified)

    result = policy.score_trust(summary, need=need)

    assert result.score == pytest.approx(score)
    assert result.state is state
    assert result.detail.startswith(f'{verified} verified trust record(s):')


def test_trust_caps_score_and_sorts_deduplicates_and_limits_types():
    summary = TrustSummary(
        subject_id=PRODUCT_ID,
        verified=5,
        verified_trust_types=[
            TrustType.SUPPLIER, TrustType.QUALITY, TrustType.ORIGIN,
            TrustType.BUSINESS_IDENTITY, TrustType.ORIGIN,
        ],
    )

    result = policy.score_trust(summary, need=NeedLevel.HIGH)

    assert result == policy.SignalResult(
        1.0, SignalState.ESTABLISHED,
        f'5 verified trust record(s): {TrustType.BUSINESS_IDENTITY.value}, '
        f'{TrustType.ORIGIN.value}, {TrustType.QUALITY.value}',
    )


@pytest.mark.parametrize(
    'counts, score, state, detail',
    [
        (None, 0.5, SignalState.UNKNOWN, 'No product evidence recorded yet'),
        ({}, 0.5, SignalState.UNKNOWN, 'No product evidence recorded yet'),
        ({'unverified': 5, 'pending_review': 3}, 0.5, SignalState.UNKNOWN, '8 product claim(s) exist but none are verified'),
        ({'rejected': 2}, 0.1, SignalState.NEGATIVE, '2 product claim(s) were reviewed and rejected'),
        ({'verified': 1, 'rejected': 2}, 0.4, SignalState.CONFLICTING, '1 verified claim(s) but also 2 rejected'),
    ],
)
def test_evidence_distinguishes_record_states(counts, score, state, detail):
    summary = None if counts is None else ProductEvidenceSummary(product_id=PRODUCT_ID, **counts)

    result = policy.score_evidence(summary, need=NeedLevel.NORMAL)

    assert result.score == pytest.approx(score)
    assert result.state is state
    assert detail in result.detail


@pytest.mark.parametrize(
    'verified, score, state',
    [(1, 0.7, SignalState.PARTIAL), (2, 0.8, SignalState.ESTABLISHED), (5, 1.0, SignalState.ESTABLISHED)],
)
@pytest.mark.parametrize('need', [NeedLevel.NORMAL, NeedLevel.HIGH])
def test_evidence_verification_boundary(verified, score, state, need):
    claims = ['origin', 'grade', 'composition', 'packaging', 'shelf life'][:verified]
    summary = ProductEvidenceSummary(product_id=PRODUCT_ID, verified=verified, verified_claims=claims)

    result = policy.score_evidence(summary, need=need)

    assert result.score == pytest.approx(score)
    assert result.state is state
    assert result.detail == f'{verified} verified product claim(s): ' + ', '.join(claims[:3])


def make_offer(price=50.0, availability=OfferAvailability.IN_STOCK, **overrides):
    fields = dict(stock_quantity=None, valid_from=None, valid_until=None)
    fields.update(overrides)
    return OfferReadModel(
        id=uuid4(), product_id=PRODUCT_ID, price=price, currency='EUR',
        availability=availability, **fields,
    )


@pytest.mark.parametrize('offers_present', [False, True])
def test_availability_without_purchasable_offers(offers_present):
    offers = [
        make_offer(stock_quantity=0),
        make_offer(availability=OfferAvailability.OUT_OF_STOCK),
        make_offer(valid_until=datetime(2000, 1, 1, tzinfo=timezone.utc)),
        make_offer(valid_from=datetime(9999, 1, 1, tzinfo=timezone.utc)),
    ] if offers_present else []

    result, chosen = policy.score_availability(offers, mode=ResponseMode.RECOMMEND)

    assert chosen is None
    assert result == policy.SignalResult(0.0, SignalState.NEGATIVE, 'No purchasable offer.')


@pytest.mark.parametrize('lowest_known_price', [0.0, 20.0])
def test_availability_prefers_in_stock_then_lowest_known_price(lowest_known_price):
    chosen_offer = make_offer(price=lowest_known_price)
    offers = [
        make_offer(price=None),
        make_offer(price=1.0, availability=OfferAvailability.PREORDER),
        make_offer(price=50.0),
        chosen_offer,
        make_offer(price=0.0, stock_quantity=0),
    ]

    result, chosen = policy.score_availability(offers, mode=ResponseMode.RECOMMEND)

    assert chosen is chosen_offer
    assert result == policy.SignalResult(1.0, SignalState.ESTABLISHED, 'In stock now.')


def test_availability_explains_price_on_request():
    first = make_offer(price=None)

    result, chosen = policy.score_availability([first, make_offer(price=None)], mode=ResponseMode.RECOMMEND)

    assert chosen is first
    assert result == policy.SignalResult(
        1.0, SignalState.ESTABLISHED, 'In stock now. Price on request (not free).',
    )


@pytest.mark.parametrize('mode, score', [(ResponseMode.RECOMMEND, 0.6), (ResponseMode.TRANSACT, 0.4)])
def test_preorder_availability_depends_on_response_mode(mode, score):
    offer = make_offer(availability=OfferAvailability.PREORDER)

    result, chosen = policy.score_availability([offer], mode=mode)

    assert chosen is offer
    assert result == policy.SignalResult(
        score, SignalState.ESTABLISHED, f'Available as {offer.availability.value} (not immediate).',
    )


@pytest.mark.parametrize(
    'score, expected_status',
    [
        (0.599, RecommendationStatus.RECOMMENDED_WITH_CAVEAT),
        (0.600, RecommendationStatus.RECOMMENDED),
        (0.850, RecommendationStatus.RECOMMENDED),
    ],
)
def test_decide_confidence_threshold_with_established_signals(score, expected_status):
    established = policy.SignalResult(0.8, SignalState.ESTABLISHED, 'verified')

    assert policy.decide(
        final_score=score, evidence=established, trust=established,
        mode=ResponseMode.RECOMMEND, evidence_need=NeedLevel.HIGH, trust_need=NeedLevel.HIGH,
    ) == (expected_status, [])


@pytest.mark.parametrize(
    'state, need, evidence_caveat, trust_caveat',
    [
        (SignalState.NEGATIVE, NeedLevel.NORMAL,
         'Product claims for this item were reviewed and rejected.',
         'Trust assertions for this item were reviewed and rejected.'),
        (SignalState.CONFLICTING, NeedLevel.NORMAL,
         'Evidence for this product is internally conflicting.',
         'Trust records for this product are internally conflicting.'),
        (SignalState.UNKNOWN, NeedLevel.NORMAL,
         'No verified evidence has been established for this product yet.',
         'Trust has not been established for this product yet.'),
        (SignalState.PARTIAL, NeedLevel.HIGH,
         'This request needs strong evidence, which is not fully established here.',
         'This request needs strong trust signals, which are not fully established here.'),
    ],
)
def test_decide_caveats_are_independent_for_evidence_and_trust(state, need, evidence_caveat, trust_caveat):
    established = policy.SignalResult(0.8, SignalState.ESTABLISHED, 'verified')
    signal = policy.SignalResult(0.5, state, 'input signal')
    for evidence, trust, expected in [
        (signal, established, [evidence_caveat]),
        (established, signal, [trust_caveat]),
        (signal, signal, [evidence_caveat, trust_caveat]),
    ]:
        assert policy.decide(
            final_score=0.95, evidence=evidence, trust=trust,
            mode=ResponseMode.RECOMMEND, evidence_need=need, trust_need=need,
        ) == (RecommendationStatus.RECOMMENDED_WITH_CAVEAT, expected)


def test_partial_signals_change_decision_when_needs_increase():
    partial = policy.SignalResult(0.7, SignalState.PARTIAL, 'one verified record')
    inputs = dict(final_score=0.8, evidence=partial, trust=partial, mode=ResponseMode.RECOMMEND)

    assert policy.decide(**inputs, evidence_need=NeedLevel.NORMAL, trust_need=NeedLevel.NORMAL) == (
        RecommendationStatus.RECOMMENDED, [],
    )
    assert policy.decide(**inputs, evidence_need=NeedLevel.HIGH, trust_need=NeedLevel.HIGH) == (
        RecommendationStatus.RECOMMENDED_WITH_CAVEAT,
        [
            'This request needs strong evidence, which is not fully established here.',
            'This request needs strong trust signals, which are not fully established here.',
        ],
    )
