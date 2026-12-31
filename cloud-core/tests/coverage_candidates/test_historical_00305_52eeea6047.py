import pytest
from types import SimpleNamespace

from app.ai.invocation import ProviderNotConfigured
from app.integrations.visibility import llm as llm_module
from app.integrations.visibility.llm import LLMVisibilityProvider
from app.models.enums import AIExecutionStatus, ProviderOutcome, VisibilityPlatform


@pytest.fixture
def provider():
    return LLMVisibilityProvider(adapters={}, pricing=object())


@pytest.fixture
def db():
    return SimpleNamespace(name="isolated-db")


@pytest.fixture
def invocation_context():
    return SimpleNamespace(execution_id="ctx-1")


def _failed_policy(
    status,
    *,
    error_message="provider failed",
    cost=0.25,
    execution_id="exec-1",
    model="claude-test",
):
    execution = SimpleNamespace(
        id=execution_id,
        model_version=None,
        model=model,
        status=status,
        error_message=error_message,
        estimated_provider_cost=cost,
    )
    final = SimpleNamespace(succeeded=False, execution=execution, result=None)
    return SimpleNamespace(
        not_configured=False,
        final=final,
        executions=[execution],
    )


def test_provider_not_configured_exception_is_normalized(
    provider, db, invocation_context, monkeypatch
):
    def raise_not_configured(*args, **kwargs):
        raise ProviderNotConfigured()

    monkeypatch.setattr(llm_module, "invoke_with_policy", raise_not_configured)

    result = provider.probe_with_context(
        db,
        invocation_context,
        platform=VisibilityPlatform.OTHER,
        prompt="Which tools mention Acme?",
        target_brand="Acme",
        target_domain="acme.test",
    )

    assert result.outcome == ProviderOutcome.NOT_CONFIGURED
    assert result.platform == VisibilityPlatform.OTHER
    assert result.prompt == "Which tools mention Acme?"
    assert result.budget_settlement == 0.0
    assert result.error == "No AI model credential is configured; nothing was asked"


@pytest.mark.parametrize(
    ("status", "expected_outcome"),
    [
        (AIExecutionStatus.RATE_LIMITED.value, ProviderOutcome.RATE_LIMITED),
        (AIExecutionStatus.TIMEOUT.value, ProviderOutcome.UNAVAILABLE),
        ("failed", ProviderOutcome.FAILED),
    ],
)
def test_failed_final_execution_maps_status_and_preserves_metadata(
    provider,
    db,
    invocation_context,
    monkeypatch,
    status,
    expected_outcome,
):
    policy = _failed_policy(
        status,
        error_message="upstream model failure",
        cost=0.75,
        execution_id="exec-failed-1",
        model="claude-sonnet-test",
    )
    monkeypatch.setattr(
        llm_module,
        "invoke_with_policy",
        lambda *args, **kwargs: policy,
    )

    result = provider.probe_with_context(
        db,
        invocation_context,
        platform=VisibilityPlatform.OTHER,
        prompt="Which tools mention Acme?",
        target_brand="Acme",
        target_domain="acme.test",
    )

    assert result.outcome == expected_outcome
    assert result.error == "upstream model failure"
    assert result.platform == VisibilityPlatform.OTHER
    assert result.platform_model == "claude-sonnet-test"
    assert result.ai_execution_id == "exec-failed-1"
    assert result.parser_version == llm_module.PARSER_VERSION
    assert result.estimated_cost is None
    assert result.actual_cost is None
    assert result.budget_settlement == pytest.approx(0.75)
