from app.ai.context_assembly import Unit


def test_render_includes_optional_section_and_evidence_details():
    unit = Unit(
        key=12,
        claim_id="claim-12",
        text="Plant contains compound X",
        section_key="Composition",
        evidence=[
            {
                "relation": "opposes",
                "directness": "direct",
                "study_type": "clinical trial",
                "sample_size": 24,
                "basis": "abstract",
                "page": 7,
                "summary": "The measured concentration was lower.",
            }
        ],
    )

    rendered = unit.render()

    assert rendered.startswith("[[U12]] Plant contains compound X\n  section: Composition")
    assert "(opposes, direct, clinical trial, n=24, read from abstract only, p.7)" in rendered
    assert "The measured concentration was lower." in rendered


def test_render_omits_absent_optional_fields():
    unit = Unit(key=3, claim_id="claim-3", text="A finding")

    assert unit.render() == "[[U3]] A finding"


def test_render_keeps_contested_and_negative_annotations():
    unit = Unit(
        key=5,
        claim_id="claim-5",
        text="No effect was observed",
        contradicted=True,
        negative=True,
    )

    rendered = unit.render()

    assert "⚠ contested: supporting and opposing evidence exist — present both, do not resolve" in rendered
    assert "note: negative / null finding — keep it" in rendered
    assert "[[U5]] No effect was observed" in rendered
