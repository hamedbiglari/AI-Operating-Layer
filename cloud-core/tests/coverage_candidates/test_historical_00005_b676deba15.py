import smtplib
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services import email_delivery


class FakeSMTP:
    def __init__(self):
        self.starttls = Mock()
        self.login = Mock()
        self.send_message = Mock()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def isolated_settings(**overrides):
    values = {
        "SMTP_HOST": "smtp.example.test",
        "SMTP_FROM": "Sender <sender@example.test>",
        "SMTP_PORT": 587,
        "SMTP_USERNAME": "",
        "SMTP_PASSWORD": None,
        "SMTP_USE_SSL": False,
        "SMTP_STARTTLS": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_send_requires_configuration_before_opening_smtp(monkeypatch):
    monkeypatch.setattr(email_delivery, "is_configured", lambda: False)
    smtp = Mock()
    monkeypatch.setattr(email_delivery.smtplib, "SMTP", smtp)

    with pytest.raises(email_delivery.DeliveryNotConfigured, match="SMTP is not fully configured"):
        email_delivery.send(to="to@example.test", subject="subject", body="body")

    smtp.assert_not_called()


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Not-Allowed": "value"},
        {"Reply-To": "reply@example.test\nBcc: other@example.test"},
        {"Reply-To": "reply@example.test\rBcc: other@example.test"},
    ],
)
def test_send_rejects_unapproved_or_injected_headers_before_transport(monkeypatch, headers):
    monkeypatch.setattr(email_delivery, "settings", isolated_settings())
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    smtp = Mock()
    monkeypatch.setattr(email_delivery.smtplib, "SMTP", smtp)

    with pytest.raises(email_delivery.DeliveryFailed, match="Invalid email header"):
        email_delivery.send(to="to@example.test", subject="subject", body="body", headers=headers)

    smtp.assert_not_called()


def test_send_delivers_plain_and_html_using_starttls_and_auth(monkeypatch):
    password = SimpleNamespace(get_secret_value=lambda: "mock-secret")
    settings = isolated_settings(SMTP_USERNAME="user", SMTP_PASSWORD=password, SMTP_STARTTLS=True)
    monkeypatch.setattr(email_delivery, "settings", settings)
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    context = object()
    monkeypatch.setattr(email_delivery.ssl, "create_default_context", Mock(return_value=context))
    smtp = FakeSMTP()
    factory = Mock(return_value=smtp)
    monkeypatch.setattr(email_delivery.smtplib, "SMTP", factory)

    email_delivery.send(
        to="to@example.test",
        subject="Hello",
        body="plain",
        html_body="<b>html</b>",
        headers={"Reply-To": "reply@example.test", "List-Unsubscribe": "<mailto:unsubscribe@example.test>"},
    )

    factory.assert_called_once_with("smtp.example.test", 587, timeout=15)
    smtp.starttls.assert_called_once_with(context=context)
    smtp.login.assert_called_once_with("user", "mock-secret")
    message = smtp.send_message.call_args.args[0]
    assert isinstance(message, EmailMessage)
    assert message["To"] == "to@example.test"
    assert message["Subject"] == "Hello"
    assert message["Reply-To"] == "reply@example.test"
    assert message["List-Unsubscribe"] == "<mailto:unsubscribe@example.test>"
    assert message.get_content_type() == "multipart/alternative"
    parts = message.iter_parts()
    plain, html = next(parts), next(parts)
    assert plain.get_content() == "plain\n"
    assert plain.get_content_type() == "text/plain"
    assert html.get_content() == "<b>html</b>\n"
    assert html.get_content_type() == "text/html"


def test_send_uses_ssl_and_skips_starttls_and_login_when_not_configured(monkeypatch):
    monkeypatch.setattr(email_delivery, "settings", isolated_settings(SMTP_USE_SSL=True))
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    context = object()
    monkeypatch.setattr(email_delivery.ssl, "create_default_context", Mock(return_value=context))
    smtp = FakeSMTP()
    factory = Mock(return_value=smtp)
    monkeypatch.setattr(email_delivery.smtplib, "SMTP_SSL", factory)

    email_delivery.send(to="to@example.test", subject="Hello", body="plain", html_body="")

    factory.assert_called_once_with("smtp.example.test", 587, timeout=15, context=context)
    smtp.starttls.assert_not_called()
    smtp.login.assert_not_called()
    message = smtp.send_message.call_args.args[0]
    assert message.get_content_type() == "text/plain"
    assert message.get_content() == "plain\n"


@pytest.mark.parametrize("error", [OSError("socket detail"), smtplib.SMTPException("smtp detail")])
def test_send_wraps_transport_errors_without_exposing_provider_message(monkeypatch, error):
    monkeypatch.setattr(email_delivery, "settings", isolated_settings())
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    factory = Mock(side_effect=error)
    monkeypatch.setattr(email_delivery.smtplib, "SMTP", factory)

    with pytest.raises(email_delivery.DeliveryFailed) as raised:
        email_delivery.send(to="to@example.test", subject="subject", body="body")

    assert str(raised.value) == type(error).__name__
    assert raised.value.__cause__ is None
