"""Regression tests for the worker-facing Knowledge Transfer Package contract."""

import pytest

from app.schemas.knowledge_transfer import instructions


def test_instructions_require_one_versioned_json_object_without_prose():
    contract = instructions()

    assert contract.startswith("Return ONLY one JSON object, no prose,")
    assert "Knowledge Transfer Package v1" in contract
    assert '"ktp_version": 1' in contract
    assert '"claims": [' in contract


@pytest.mark.parametrize(
    "field",
    ["open_questions", "gaps", "assumptions", "rejected_interpretations", "processing_status"],
)
def test_instructions_include_package_reporting_fields(field):
    assert f'"{field}"' in instructions()


def test_instructions_require_incomplete_work_to_be_reported_and_held_for_review():
    contract = instructions()

    assert "Set processing_status to complete only after processing every supplied segment" in contract
    assert "otherwise state what remains unprocessed" in contract
    assert "An incomplete package is kept for review and cannot update claims" in contract


def test_instructions_require_verbatim_evidence_and_label_indirect_evidence():
    contract = instructions()

    assert "Every claim needs at least one evidence item quoted verbatim" in contract
    assert '"relation": "supports"|"contradicts"' in contract
    assert '"directness": "direct"|"indirect"' in contract
    assert (
        "If evidence is about a different substance than the subject, "
        "mark it indirect and name it in `about`."
    ) in contract
