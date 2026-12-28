import pytest

from app.services.citation_resolver import _authors, compress












@pytest.mark.parametrize(
    ("numbers", "expected"),
    [
        pytest.param([5, 6, 7], "5–7", id="final-run-ended-by-sentinel"),
        pytest.param([1, 2, 3, 5, 6, 7], "1–3,5–7", id="consecutive-runs-reset-after-gap"),
        pytest.param([10, 11, 12, 14], "10–12,14", id="final-singleton-after-range"),
    ],
)
def test_compress_handles_sentinel_termination_and_run_resets(
    numbers: list[int], expected: str
) -> None:
    assert compress(numbers) == expected
