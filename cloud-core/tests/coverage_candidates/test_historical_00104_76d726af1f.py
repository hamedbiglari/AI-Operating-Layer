from __future__ import annotations

import pytest

from app.ai import context_assembly as ca


def _unit(key: int, text: str, *, importance: float = 0.0,
          conflicts: list[str] | None = None,
          evidence: list[dict] | None = None) -> ca.Unit:
    return ca.Unit(
        key=key,
        claim_id=f"claim-{key}",
        text=text,
        evidence=evidence or [],
        conflict_ids=conflicts or [],
        importance=importance,
    )


def test_pack_rejects_budget_too_small_for_a_unit_header() -> None:
    with pytest.raises(ValueError, match="context budget too small"):
        ca.pack([], budget_tokens=49)


def test_pack_places_members_of_an_oversized_conflict_group_individually() -> None:
    first = _unit(1, "first", importance=2.0, conflicts=["shared-conflict"])
    second = _unit(2, "second", importance=1.0, conflicts=["shared-conflict"])
    # Each unit fits on its own, while the conflict group does not fit together.
    first.text = "a" * 220
    second.text = "b" * 220

    packs = ca.pack([first, second], budget_tokens=100)

    placed = {unit.key: pack.index for pack in packs for unit in pack.units}
    assert set(placed) == {1, 2}
    assert placed[1] != placed[2]
    assert [pack.index for pack in packs] == [0, 1]
    assert all(pack.tokens <= 100 for pack in packs)


def test_pack_splits_oversized_unit_and_records_part_totals() -> None:
    oversized = _unit(
        7,
        "claim with evidence",
        evidence=[{"summary": "first evidence"}, {"summary": "second evidence"}],
    )
    # Ensure rendered content exceeds the 100-token budget without relying on a
    # nonexistent Unit.tokens constructor argument.
    oversized.evidence = [{"summary": "x" * 900}, {"summary": "y" * 900}]

    packs = ca.pack([oversized], budget_tokens=100)

    split_units = [unit for pack in packs for unit in pack.units]
    assert len(split_units) > 1
    assert all(unit.key == 7 for unit in split_units)
    assert all(pack.tokens <= 100 for pack in packs)
    part_records = [record for pack in packs for record in pack.parts]
    assert len(part_records) == len(split_units)
    assert [part for _, part, _ in part_records] == list(range(1, len(part_records) + 1))
    assert all(total == len(part_records) for _, _, total in part_records)
    assert "".join(e["summary"] for unit in split_units for e in unit.evidence) == "x" * 900 + "y" * 900
