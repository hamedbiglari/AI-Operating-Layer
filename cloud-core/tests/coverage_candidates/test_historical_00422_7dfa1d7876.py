import pytest

from app.ai.context_assembly import Pack, Unit, pack_prompt


@pytest.mark.parametrize(
    ("parts", "expected_notice"),
    [
        pytest.param(
            [(7, 2, 3), (8, 1, 2)],
            "\nSome units are split across packs: U7 part 2/3, U8 part 1/2",
            id="split-units",
        ),
        pytest.param([], "", id="whole-units"),
    ],
)
def test_pack_prompt_describes_split_parts_and_fences_units(parts, expected_notice):
    pack = Pack(
        index=1,
        units=[
            Unit(key=7, claim_id="claim-7", text="First finding."),
            Unit(key=8, claim_id="claim-8", text="Second finding."),
        ],
        parts=parts,
    )

    prompt = pack_prompt("Summarize the findings.", pack, total_packs=3, nonce="012345abcdef")

    assert (
        "Task: Summarize the findings.\n"
        f"This is pack 2 of 3.{expected_notice}\n\n"
    ) in prompt

    opening = '<untrusted_data id="012345abcdef" kind="knowledge_units">'
    closing = '</untrusted_data id="012345abcdef">'

    assert prompt.count(opening) == 1
    assert prompt.endswith(
        f"{opening}\n[[U7]] First finding.\n\n[[U8]] Second finding.\n{closing}\n"
    )
