import pytest

from app.ai.context_assembly import Unit, _split


@pytest.fixture
def unit():
    return Unit(
        key=7,
        claim_id="claim-7",
        text="A useful finding",
        section_key="results",
        evidence=[{"summary": "first"}, {"summary": "second"}],
        conflict_ids=["conflict-1"],
        contradicted=True,
        negative=True,
        source_ids=["source-1"],
        importance=0.75,
        scores={"quality": 0.8},
    )


def test_split_keeps_all_evidence_together_when_it_fits(unit):
    parts = _split(unit, budget=10_000)

    assert len(parts) == 1
    part = parts[0]
    assert part.key == unit.key
    assert part.claim_id == unit.claim_id
    assert part.text == unit.text
    assert part.section_key == unit.section_key
    assert part.conflict_ids == unit.conflict_ids
    assert part.contradicted is True
    assert part.negative is True
    assert part.source_ids == unit.source_ids
    assert part.importance == unit.importance
    assert part.scores == unit.scores
    assert [ev["summary"] for ev in part.evidence] == ["first", "second"]


def test_split_emits_current_evidence_before_overflowing_next_item():
    unit = Unit(key=1, claim_id="c", text="x", evidence=[{"summary": "a"}, {"summary": "b"}])
    budget = Unit(key=1, claim_id="c", text="x", evidence=[{"summary": "a"}]).tokens

    parts = _split(unit, budget=budget)

    assert [[ev["summary"] for ev in part.evidence] for part in parts] == [["a"], ["b"]]
    assert all(part.key == 1 for part in parts)


@pytest.mark.parametrize(
    ("summary", "budget", "expected_lengths", "continuations"),
    [
        ("", 1, [0], ["1/1"]),
        ("z" * 201, 0, [200, 1], ["1/2", "2/2"]),
        ("q" * 400, 100, [200, 200], ["1/2", "2/2"]),
    ],
)
def test_oversized_single_evidence_summary_is_chunked_with_continuation_metadata(
    summary, budget, expected_lengths, continuations
):
    evidence = {"summary": summary, "origin": "test"}
    unit = Unit(key=4, claim_id="c4", text="claim", evidence=[evidence])

    parts = _split(unit, budget=budget)

    assert [len(part.evidence[0]["summary"]) for part in parts] == expected_lengths
    assert [part.evidence[0]["summary"] for part in parts] == [
        summary[:200], summary[200:400]
    ][:len(parts)]
    assert [part.evidence[0]["continued"] for part in parts] == continuations
    assert all(part.evidence[0]["origin"] == "test" for part in parts)
    assert all(part.key == unit.key and part.claim_id == unit.claim_id for part in parts)
    assert "".join(part.evidence[0]["summary"] for part in parts) == summary


def test_split_returns_one_empty_evidence_part_when_input_has_no_evidence(unit):
    unit.evidence = []

    parts = _split(unit, budget=10)

    assert len(parts) == 1
    assert parts[0].evidence == []
    assert parts[0].key == unit.key
