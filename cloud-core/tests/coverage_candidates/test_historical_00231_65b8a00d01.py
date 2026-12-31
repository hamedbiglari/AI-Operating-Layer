"""Regression tests for the synthesis coverage audit and sentence marker scope."""

import pytest

from app.ai.context_assembly import Unit, compare, sentences_with_units


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Override the suite's Redis-backed fixture for these pure unit tests."""


def _unit(key, *, conflict_id=None):
    return Unit(
        key=key,
        claim_id=f"claim-{key}",
        text=f"Claim {key}",
        conflict_ids=[conflict_id] if conflict_id is not None else [],
    )


@pytest.mark.parametrize("reason", ["", "   ", "source could not be verified"])
def test_declared_omission_is_counted_and_has_an_audit_reason(reason):
    units = [_unit(1), _unit(2), _unit(3)]
    output = f"Reported claim. [[U1]]\n---LEDGER---\nU2 omitted: {reason}\n"

    result = compare(units, output, unprocessed={3})

    assert result.statuses == {1: "represented", 2: "omitted", 3: "pending"}
    assert result.reasons[2] == (reason.strip() or "declared omitted without a reason")
    assert "budget" in result.reasons[3]
    assert result.counts["input"] == 3
    assert result.counts["omitted"] == result.counts["pending"] == 1
    assert result.information_loss_rate == 0.5
    assert result.complete is False


@pytest.mark.parametrize(
    ("body", "ledger", "statuses", "findings", "complete"),
    [
        pytest.param(
            "First side. [[U1]] Second side. [[U2]]", "",
            {1: "contradictory", 2: "contradictory"}, [], True,
            id="both-sides-cited",
        ),
        pytest.param(
            "Conflict remains unresolved.",
            "U1 unresolved: insufficient evidence\nU2 unresolved: insufficient evidence\n",
            {1: "unresolved", 2: "unresolved"}, [], True,
            id="neither-side-cited",
        ),
        pytest.param(
            "First side. [[U1]]", "U2 unresolved: insufficient evidence\n",
            {1: "contradictory", 2: "unresolved"},
            ["contradiction_collapsed: conflict study-disagreement — only one side cited (missing U2)"],
            False,
            id="one-side-cited",
        ),
    ],
)
def test_conflict_collapse_depends_on_which_members_are_cited(
    body, ledger, statuses, findings, complete
):
    units = [_unit(1, conflict_id="study-disagreement"), _unit(2, conflict_id="study-disagreement")]

    result = compare(units, f"{body}\n---LEDGER---\n{ledger}")

    assert result.statuses == statuses
    assert result.findings == findings
    assert result.counts["omitted"] == 0
    assert result.information_loss_rate == 0.0
    assert result.complete is complete


def test_merge_requires_a_cited_target_and_unknown_citations_are_reported():
    units = [_unit(key) for key in range(1, 5)]
    output = (
        "Combined finding. [[U1]] Unsupported reference. [[U9]]\n"
        "---LEDGER---\n"
        "U2 merged_into U1: same finding\n"
        "U3 merged_into U4: related finding\n"
        "U4 transformed: expressed qualitatively\n"
    )

    result = compare(units, output)

    assert result.statuses == {1: "represented", 2: "merged", 3: "omitted", 4: "transformed"}
    assert result.merged_into == {2: 1}
    assert result.reasons == {
        2: "same finding",
        3: "declared merged into U4, which is not in the text",
        4: "expressed qualitatively",
    }
    assert result.findings == ["text cites unit(s) that were never supplied: U9"]
    assert result.information_loss_rate == 0.25
    assert result.complete is False


@pytest.mark.parametrize("stop", [".", "!", "?", "؟"])
@pytest.mark.parametrize("gap", [" ", "\t"])
def test_sentences_keep_first_marker_order_and_scope(stop, gap):
    body = f"First{stop}{gap}[[U7]][[U3]][[U7]]{gap}Second [[U8]]{stop}"

    assert sentences_with_units(body) == [(f"First{stop}", [7, 3]), (f"Second{stop}", [8])]


def test_markers_after_a_sentence_stop_belong_to_that_sentence():
    body = "First. [[U7]] [[U8]] Second."

    assert sentences_with_units(body) == [("First.", [7, 8]), ("Second.", [])]
