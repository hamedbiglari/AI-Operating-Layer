from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.models.synthesis import SynthesisRun
from app.services import synthesis_service


@pytest.mark.parametrize(
    ("status", "result_text"),
    [
        ("failed", "A completed-looking synthesis body [[U1]]."),
        ("running", "A synthesis body that is not audited yet [[U1]]."),
        ("draft", "A draft synthesis body [[U1]]."),
        ("completed", ""),
        ("completed_with_gaps", None),
    ],
)
def test_to_publication_rejects_runs_that_are_not_audited_or_have_no_result(
    db_session, status, result_text
):
    run = SynthesisRun(status=status, result_text=result_text)

    with pytest.raises(HTTPException) as exc_info:
        synthesis_service.to_publication(db_session, run)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "Only an audited synthesis can be published."
