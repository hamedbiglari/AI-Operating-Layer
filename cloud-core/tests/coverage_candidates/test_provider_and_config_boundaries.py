"""Exercise configuration validation and HTTP transports without any external connections."""
import secrets

import httpx
import pytest

from app.core.config import InsecureProductionConfigError, Settings, settings
from app.integrations.llm.base import AdapterError, ModelRequest
from app.models.enums import AIOperationType, AIParentType
from app.services import ai_execution_service
from tests import test_perplexity_adapter as sonar
from tests import test_xai_adapter as grok
from tests.test_phase17_ai_execution import make_run


def _production(**options):
    isolated = dict(APP_ENV="production", APP_DEBUG=False, PAYMENT_PROVIDER="",
                    SECRET_KEY=secrets.token_hex(32), DATABASE_URL="postgresql://test.invalid/isolated",
                    PUBLIC_BASE_URL="https://public.example.org", DASHBOARD_URL="https://app.example.org")
    return Settings(_env_file=None, **(isolated | options))


@pytest.mark.parametrize("options,reason", [
    ({"SESSION_COOKIE_SAMESITE": "invalid"}, "SESSION_COOKIE_SAMESITE"),
    ({"SESSION_COOKIE_SAMESITE": "none", "APP_ENV": "development"}, "requires a Secure cookie"),
    ({"DASHBOARD_URL": "http://dashboard.example.org"}, "DASHBOARD_URL must be"),
    ({"PUBLIC_BASE_URL": "http://public.example.org"}, "PUBLIC_BASE_URL must be"),
    ({"TELEGRAM_BOT_USERNAME": "test_support"}, "Telegram support requires"),
    ({"TELEGRAM_WEBHOOK_SECRET": "short"}, "TELEGRAM_WEBHOOK_SECRET must be"),
    ({"TELEGRAM_BOT_USERNAME": "test_support", "PUBLIC_BASE_URL": ""}, "required when Telegram"),
    ({"WHATSAPP_PHONE_NUMBER_ID": "123"}, "WhatsApp support requires"),
    ({"WHATSAPP_VERIFY_TOKEN": "short"}, "WHATSAPP_VERIFY_TOKEN must be"),
    ({"WHATSAPP_PHONE_NUMBER_ID": "123", "PUBLIC_BASE_URL": ""}, "required when WhatsApp"),
])
def test_deployment_rejects_unsafe_cookie_url_and_incomplete_support_configuration(options, reason):
    with pytest.raises(InsecureProductionConfigError, match=reason):
        _production(**options)


def test_complete_support_configuration_requires_https_and_accepts_secure_cross_site_sessions():
    config = _production(
        SESSION_COOKIE_SAMESITE="none", TELEGRAM_BOT_USERNAME="test_support",
        TELEGRAM_BOT_TOKEN=secrets.token_urlsafe(32), TELEGRAM_WEBHOOK_SECRET=secrets.token_urlsafe(32),
        WHATSAPP_PHONE_NUMBER_ID="123", WHATSAPP_BUSINESS_PHONE="+12025550129",
        WHATSAPP_ACCESS_TOKEN=secrets.token_urlsafe(32), WHATSAPP_APP_SECRET=secrets.token_urlsafe(32),
        WHATSAPP_VERIFY_TOKEN=secrets.token_urlsafe(32),
    )
    assert config.session_cookie_secure and config.SESSION_COOKIE_SAMESITE == "none"


@pytest.fixture
def invocation(client, db_session, funded_register_org):
    run = make_run(client, db_session, funded_register_org())

    def invoke(module, handler, *, key=True):
        provider = "perplexity" if module is sonar else "xai"
        execution = ai_execution_service.start_execution(
            db_session, organization_id=run.organization_id, parent_type=AIParentType.VISIBILITY_RUN,
            parent_id=run.id, operation_type=AIOperationType.CHAT, provider=provider, model="test-model",
        )
        adapter = module.adapter(handler, key=secrets.token_urlsafe(32) if key else None)
        assert adapter.is_configured() is key
        return adapter.invoke(ModelRequest(prompt="Verify the cited finding", max_output_tokens=40),
                              model="test-model", execution=execution)

    return invoke


@pytest.mark.parametrize("module", [sonar, grok])
def test_unconfigured_adapter_cannot_send_any_request(module, invocation):
    with pytest.raises(AdapterError) as error:
        invocation(module, lambda request: pytest.fail("No credential configured"), key=False)
    assert error.value.error_code == "not_configured" and not error.value.retryable


@pytest.mark.parametrize("module", [sonar, grok])
def test_provider_refuses_malformed_usage_output_and_missing_status(module, invocation):
    for changes in ({"output": {}}, {"usage": ["bad"]}, {"status": "in_progress"},
                    {"incomplete_details": ["bad"]}, {"output": []}):
        with pytest.raises(AdapterError) as error:
            invocation(module, module.responds(body=module.answer() | changes))
        assert error.value.error_code == "invalid_response" and not error.value.retryable


@pytest.mark.parametrize("module", [sonar, grok])
def test_plain_assistant_text_only_and_missing_usage_is_unknown(module, invocation):
    body = module.answer()
    body["output"] = [
        {"role": "user", "type": "message", "content": "untrusted"},
        {"type": "message", "role": "assistant", "content": None},
        {"type": "message", "role": "assistant", "content": [None, {"type": "other", "text": "not output"}]},
        {"type": "message", "role": "assistant", "content": "Supported"},
    ]
    body.pop("usage")
    result = invocation(module, module.responds(body=body))
    assert result.text == "Supported"
    assert result.input_tokens is None and result.output_tokens is None


def test_sonar_does_not_turn_missing_or_invalid_cost_into_free_usage(invocation):
    for amount in (False, None, "malformed", "NaN", "-0.01"):
        body = sonar.answer(usage={"cost": {"total_cost": amount}})
        result = invocation(sonar, sonar.responds(body=body))
        assert result.actual_cost is None and result.text == "finding"


@pytest.mark.parametrize("module", [sonar, grok])
def test_provider_probe_and_invocation_keep_transport_errors_distinct(module, invocation):
    for error_type, code in [(httpx.ReadTimeout, "timeout"), (httpx.ConnectError, "network_error")]:
        def offline(request):
            raise error_type("detail withheld", request=request)

        state, status, message = module.adapter(offline).test_connection()
        assert (state, status) == ("FAIL", None) and "detail withheld" not in message
        with pytest.raises(AdapterError) as error:
            invocation(module, offline)
        assert error.value.error_code == code and error.value.retryable
    assert module.adapter(module.responds(status=403)).test_connection() == (
        "FAIL", 403, "Provider answered HTTP 403",
    )


def test_sonar_stops_at_the_response_byte_cap(monkeypatch, invocation):
    monkeypatch.setattr(settings, "AI_MAX_RESPONSE_BYTES", 64)
    with pytest.raises(AdapterError) as error:
        invocation(sonar, sonar.responds(body=sonar.answer(text="x" * 2048)))
    assert error.value.error_code == "response_too_large" and not error.value.retryable
