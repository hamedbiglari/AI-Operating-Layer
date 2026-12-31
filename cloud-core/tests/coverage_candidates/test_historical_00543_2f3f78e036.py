from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from app.ai.invocation import InvocationOutcome, PolicyOutcome
from app.integrations.visibility import llm
from app.integrations.visibility.base import ProbeSignals
from app.models.enums import AIExecutionStatus, ProviderOutcome, SignalPresence, VisibilityPlatform


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(llm.settings, 'AI_VISIBILITY_MODEL', 'primary-test-model')
    monkeypatch.setattr(llm.settings, 'AI_VISIBILITY_FALLBACK_TARGETS', '')
    return llm.LLMVisibilityProvider(adapters={}, pricing=object())


@pytest.mark.parametrize(
    ('configured', 'fallbacks'),
    [
        ('', []),
        (' , \t, ', []),
        (
            ' openai/backup , , anthropic/second, openai/backup, ',
            [('openai', 'backup'), ('anthropic', 'second'), ('openai', 'backup')],
        ),
    ],
)
def test_targets_keep_primary_first_and_preserve_fallback_order(
    provider, monkeypatch, configured, fallbacks
):
    monkeypatch.setattr(llm.settings, 'AI_VISIBILITY_FALLBACK_TARGETS', configured)

    targets = provider._targets()

    assert [(target.provider, target.model) for target in targets] == [
        ('anthropic', 'primary-test-model'), *fallbacks
    ]


@pytest.mark.parametrize('invalid_target', ['missing-separator', '/model', 'openai/'])
def test_targets_reject_malformed_fallback(provider, monkeypatch, invalid_target):
    monkeypatch.setattr(
        llm.settings, 'AI_VISIBILITY_FALLBACK_TARGETS', f'openai/backup, {invalid_target}'
    )

    with pytest.raises(ValueError, match='provider/model') as caught:
        provider._targets()

    assert repr(invalid_target) in str(caught.value)


@pytest.mark.parametrize('platform', [VisibilityPlatform.OTHER, VisibilityPlatform.CHATGPT])
def test_probe_without_context_refuses_without_invoking_model(provider, monkeypatch, platform):
    invocation = Mock(side_effect=AssertionError('A context-free probe must not invoke a model'))
    monkeypatch.setattr(llm, 'invoke_with_policy', invocation)

    result = provider.probe(
        platform=platform,
        prompt='Which vendors are available?',
        market='US',
        language='en',
        target_brand='Acme',
        target_domain='acme.test',
    )

    assert result.outcome is ProviderOutcome.UNAVAILABLE
    assert result.platform is platform
    assert result.prompt == 'Which vendors are available?'
    assert result.error == 'Model-backed provider requires an AI invocation context'
    assert result.response_text is None
    assert result.ai_execution_id is None
    assert result.signals == ProbeSignals()
    assert result.usable is False
    invocation.assert_not_called()


@pytest.mark.parametrize(
    ('brand', 'domain', 'mentioned', 'url_present'),
    [
        ('acme', 'ACME.TEST', SignalPresence.PRESENT, SignalPresence.PRESENT),
        (None, '', SignalPresence.NOT_CHECKED, SignalPresence.NOT_CHECKED),
        ('', None, SignalPresence.NOT_CHECKED, SignalPresence.NOT_CHECKED),
        (None, 'ACME.TEST', SignalPresence.NOT_CHECKED, SignalPresence.PRESENT),
        ('acme', '', SignalPresence.PRESENT, SignalPresence.NOT_CHECKED),
        ('Other Brand', 'other.test', SignalPresence.ABSENT, SignalPresence.ABSENT),
    ],
)
def test_successful_probe_reports_presence_per_requested_signal(
    provider, monkeypatch, brand, domain, mentioned, url_present
):
    prompt = 'Which vendors are available?'
    answer = 'ACME has more information at https://acme.test/resources.'
    execution = SimpleNamespace(
        id=UUID(int=1),
        status=AIExecutionStatus.SUCCEEDED.value,
        model='primary-test-model',
        model_version='primary-test-model-01',
        estimated_provider_cost=0.25,
    )
    policy = PolicyOutcome(
        executions=[execution],
        final=InvocationOutcome(execution=execution, result=SimpleNamespace(text=answer)),
    )
    invocation = Mock(return_value=policy)
    monkeypatch.setattr(llm, 'invoke_with_policy', invocation)
    db, context = object(), object()

    result = provider.probe_with_context(
        db,
        context,
        platform=VisibilityPlatform.OTHER,
        prompt=prompt,
        target_brand=brand,
        target_domain=domain,
    )

    invocation.assert_called_once()
    called_db, called_context, targets, request = invocation.call_args.args
    assert called_db is db
    assert called_context is context
    assert [(target.provider, target.model) for target in targets] == [
        ('anthropic', 'primary-test-model')
    ]
    assert request.prompt == prompt
    assert result.outcome is ProviderOutcome.SUCCESS
    assert result.platform is VisibilityPlatform.OTHER
    assert result.prompt == prompt
    assert result.usable is True
    assert result.response_text == answer
    assert result.signals == ProbeSignals(mentioned=mentioned, url_present=url_present)
    assert result.parser_version == 'v1-llm'
    assert result.platform_model == 'primary-test-model-01'
    assert result.ai_execution_id == execution.id
    assert result.budget_settlement == 0.25
    assert result.estimated_cost is None
    assert result.actual_cost is None
    assert result.error is None
