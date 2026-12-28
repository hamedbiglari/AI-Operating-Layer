import pytest

from app.models.enums import SyncJobStatus
from app.services.ingestion_job_service import RetryNotEligible


@pytest.mark.parametrize(
    "status",
    [SyncJobStatus.QUEUED, SyncJobStatus.FAILED, SyncJobStatus.SUCCEEDED],
)
def test_retry_not_eligible_preserves_status_and_formats_message(status):
    error = RetryNotEligible(status)

    assert error.current_status is status
    assert str(error) == f"job is {status.value}, not retryable"
    assert isinstance(error, Exception)
