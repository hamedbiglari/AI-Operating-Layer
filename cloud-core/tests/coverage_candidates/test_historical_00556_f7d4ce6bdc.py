from uuid import uuid4

import pytest

from app.models.enums import AccessDecision, AccessPurpose, AccessTier, ActorType
from app.services.access_policy_service import Evaluation, _first_tier


@pytest.mark.parametrize("tier", list(AccessTier))
def test_first_tier_returns_free_for_human_regardless_of_policies(tier):
    agent_id = uuid4()
    conflicting_policy = type(
        "Policy",
        (),
        {
            "agent_id": agent_id,
            "actor_type": None,
            "purpose": AccessPurpose.ANSWERING,
            "tier": tier,
        },
    )()

    result = _first_tier(
        [conflicting_policy], agent_id, ActorType.HUMAN, AccessPurpose.ANSWERING
    )

    assert result is AccessTier.FREE


def test_first_tier_does_not_read_policies_for_human():
    class PoliciesThatMustNotBeInspected(list):
        def __iter__(self):
            raise AssertionError("human tier resolution should return before policy iteration")

    assert (
        _first_tier(
            PoliciesThatMustNotBeInspected(),
            uuid4(),
            ActorType.HUMAN,
            AccessPurpose.ANSWERING,
        )
        is AccessTier.FREE
    )


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        (AccessDecision.ALLOWED, True),
        (AccessDecision.NOT_CONFIGURED, True),
        (AccessDecision.PAYMENT_REQUIRED, False),
        (AccessDecision.BLOCKED, False),
    ],
)
def test_evaluation_is_allowed_reflects_decision(decision, expected):
    evaluation = Evaluation(
        decision=decision,
        tier=AccessTier.UNSET,
        matched_policy_id=None,
        reason=None,
        terms_url=None,
        http_status=200,
    )

    assert evaluation.is_allowed is expected
