"""Independent contract tests for the LLM adapter boundary."""

import sys
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import inspect
from tests.test_phase17_ai_execution import make_run

from app.integrations import llm
from app.integrations.llm import base
from app.models.ai_execution import AIExecution
from app.models.enums import AIExecutionStatus, AIOperationType, AIParentType


NOW = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        (None, None),
        ('', None),
        ('   ', None),
        ('soon', None),
        ('-5', None),
        ('999999', None),
        ('120', 120),
        (' 120 ', 120),
        ('0', 1),
        ('1', 1),
        ('86400', 86400),
        ('86401', None),
    ],
)
def test_parse_retry_after_delta_seconds(value, expected):
    assert base.parse_retry_after(value) == expected


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ('Tue, 20 Oct 2026 12:05:00 GMT', 300),
        ('Tue, 20 Oct 2026 14:05:00 +0200', 300),
        ('Tue, 20 Oct 2026 12:05:00', None),
        ('Tue, 20 Oct 2026 11:00:00 GMT', None),
        ('Tue, 20 Oct 2026 12:00:00 GMT', 1),
        ('Wed, 21 Oct 2026 12:00:00 GMT', 86400),
        ('Wed, 21 Oct 2026 12:00:01 GMT', None),
    ],
)
def test_parse_retry_after_http_date(value, expected):
    assert base.parse_retry_after(value, now=NOW) == expected


def test_parse_retry_after_uses_current_utc_time_when_now_is_omitted(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is timezone.utc
            return NOW

    monkeypatch.setattr(base, 'datetime', FrozenDateTime)
    assert base.parse_retry_after('Tue, 20 Oct 2026 12:05:00 GMT') == 300


def test_invocation_permit_rejects_missing_or_wrong_record_type():
    with pytest.raises(base.InvocationPermitError, match='without an AIExecution record'):
        base.require_invocation_permit(None)

    with pytest.raises(base.InvocationPermitError, match='without an AIExecution record'):
        base.require_invocation_permit(object())


def test_invocation_permit_requires_a_persistent_running_execution(db_session, client, funded_register_org):
    run = make_run(client, db_session, funded_register_org())
    running = AIExecutionStatus.RUNNING.value
    execution = AIExecution(
        organization_id=run.organization_id,
        parent_type=AIParentType.VISIBILITY_RUN.value,
        visibility_run_id=run.id,
        operation_type=AIOperationType.CHAT.value,
        provider='local-test',
        model='local-test-model',
        started_at=NOW,
        status=running,
    )
    with pytest.raises(base.InvocationPermitError, match='before its AIExecution was persisted'):
        base.require_invocation_permit(execution)

    execution.id = uuid4()
    db_session.add(execution)
    assert inspect(execution).pending
    with pytest.raises(base.InvocationPermitError, match='before its AIExecution was persisted'):
        base.require_invocation_permit(execution)

    db_session.flush()
    assert db_session.get(AIExecution, execution.id) is execution
    assert base.require_invocation_permit(execution) is None

    execution.status = AIExecutionStatus.SUCCEEDED.value
    execution.completed_at = NOW
    db_session.flush()
    assert inspect(execution).persistent
    with pytest.raises(base.InvocationPermitError, match='against a non-RUNNING AIExecution'):
        base.require_invocation_permit(execution)

    db_session.expunge(execution)
    execution.status = running  # Detached objects cannot grant a permit.
    assert inspect(execution).detached
    with pytest.raises(base.InvocationPermitError, match='before its AIExecution was persisted'):
        base.require_invocation_permit(execution)


def test_get_adapter_loads_builtin_providers_from_an_empty_registry(monkeypatch):
    monkeypatch.setattr(base, '_REGISTRY', {})
    providers = ('anthropic', 'openai')
    missing = object()
    saved_imports = {}
    for provider in providers:
        module_name = f'{llm.__name__}.{provider}'
        saved_imports[provider] = (
            module_name,
            sys.modules.pop(module_name, missing),
            vars(llm).pop(provider, missing),
        )

    try:
        # Looking up an unknown provider on first use also initializes the registry.
        assert base.get_adapter('unknown-provider') is None

        openai = base.get_adapter('openai')
        anthropic = base.get_adapter('anthropic')
        assert isinstance(openai, llm.openai.OpenAIAdapter)
        assert isinstance(anthropic, llm.anthropic.AnthropicAdapter)
        assert openai.provider == 'openai'
        assert anthropic.provider == 'anthropic'
        assert base.get_adapter('openai') is openai
        assert base.get_adapter('anthropic') is anthropic
        assert base.get_adapter('OPENAI') is None
    finally:
        for provider, (module_name, module, package_attr) in saved_imports.items():
            sys.modules.pop(module_name, None)
            vars(llm).pop(provider, None)
            if module is not missing:
                sys.modules[module_name] = module
            if package_attr is not missing:
                setattr(llm, provider, package_attr)
