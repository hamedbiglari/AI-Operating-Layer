from types import SimpleNamespace

import pytest

from app.integrations.llm import test_provider
from app.integrations.llm.base import AdapterError, ModelRequest
from app.models.enums import AIExecutionStatus


MODEL = "regression-model"


@pytest.fixture
def permitted_execution(monkeypatch):
    execution = SimpleNamespace(id="execution-304")

    def require_test_permit(candidate):
        assert candidate is execution

    monkeypatch.setattr(test_provider, "require_invocation_permit", require_test_permit)
    monkeypatch.setattr(test_provider, "_calls", {})
    return execution


@pytest.fixture
def model_request():
    return ModelRequest(prompt="Synthetic regression prompt", max_output_tokens=32)


def test_disabled_provider_refuses_invocation_without_using_call_allowance(
    monkeypatch, permitted_execution, model_request
):
    monkeypatch.delenv("TEST_PROVIDER_ENABLED", raising=False)
    adapter = test_provider.TestProviderAdapter(api_key="test:rate_limit_after:1")

    with pytest.raises(AdapterError) as caught:
        adapter.invoke(model_request, model=MODEL, execution=permitted_execution)

    error = caught.value
    assert error.error_code == "not_configured"
    assert error.status is AIExecutionStatus.FAILED
    assert error.retryable is False
    assert error.safe_message == "TEST_PROVIDER is disabled"

    monkeypatch.setenv("TEST_PROVIDER_ENABLED", "1")
    result = adapter.invoke(model_request, model=MODEL, execution=permitted_execution)
    assert result.text == f"[TEST_PROVIDER {MODEL}] processed"
    assert (result.input_tokens, result.output_tokens) == (10, 5)
    assert result.provider_request_id == f"test-{permitted_execution.id}"
    assert result.model_version == f"{MODEL}-test"
    assert result.actual_cost is None

    with pytest.raises(AdapterError) as rate_limit:
        adapter.invoke(model_request, model=MODEL, execution=permitted_execution)

    assert rate_limit.value.error_code == "rate_limited"
    assert rate_limit.value.status is AIExecutionStatus.RATE_LIMITED
    assert rate_limit.value.retryable is True


def test_scripted_timeout_remains_retryable_on_repeated_invocations(
    monkeypatch, permitted_execution, model_request
):
    monkeypatch.setenv("TEST_PROVIDER_ENABLED", "1")
    adapter = test_provider.TestProviderAdapter(api_key="test:timeout#regression-304")

    for _ in range(2):
        with pytest.raises(AdapterError) as caught:
            adapter.invoke(model_request, model=MODEL, execution=permitted_execution)

        error = caught.value
        assert error.error_code == "timeout"
        assert error.status is AIExecutionStatus.TIMEOUT
        assert error.retryable is True
        assert error.safe_message == "TEST_PROVIDER: timeout (scripted)"
