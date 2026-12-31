import pytest
from pydantic import SecretStr

from app.services import email_delivery


@pytest.fixture
def smtp_settings(monkeypatch):
    """Set deterministic, valid SMTP settings without reading environment values."""
    monkeypatch.setattr(email_delivery.settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(email_delivery.settings, "SMTP_FROM", "AIOL <mailer@example.test>")
    monkeypatch.setattr(email_delivery.settings, "SMTP_PORT", 587)
    monkeypatch.setattr(email_delivery.settings, "SMTP_USERNAME", None)
    monkeypatch.setattr(email_delivery.settings, "SMTP_PASSWORD", None)
    return email_delivery.settings


def test_missing_configuration_returns_empty_for_valid_settings(smtp_settings):
    assert email_delivery.missing_configuration() == []


@pytest.mark.parametrize("host", [None, "", " \t "])
def test_missing_configuration_reports_blank_host(smtp_settings, host):
    smtp_settings.SMTP_HOST = host
    assert email_delivery.missing_configuration() == ["SMTP_HOST"]


@pytest.mark.parametrize("sender", [None, "", " \t ", "Mailer", "Mailer <invalid>", "mailer@example.test\nBcc: victim@example.test"])
def test_missing_configuration_reports_invalid_sender(smtp_settings, sender):
    smtp_settings.SMTP_FROM = sender
    assert email_delivery.missing_configuration() == ["SMTP_FROM"]


@pytest.mark.parametrize("port", [0, -1, 65536, "0", "65536", "not-a-port", None])
def test_missing_configuration_reports_invalid_port(smtp_settings, port):
    smtp_settings.SMTP_PORT = port
    assert email_delivery.missing_configuration() == ["SMTP_PORT"]


@pytest.mark.parametrize(
    ("username", "password", "expected"),
    [
        ("mailer", None, ["SMTP_USERNAME and SMTP_PASSWORD"]),
        (None, SecretStr("secret"), ["SMTP_USERNAME and SMTP_PASSWORD"]),
        ("mailer", SecretStr("secret"), []),
        (None, None, []),
        ("  ", None, []),
    ],
)
def test_missing_configuration_requires_credentials_as_a_pair(smtp_settings, username, password, expected):
    smtp_settings.SMTP_USERNAME = username
    smtp_settings.SMTP_PASSWORD = password
    assert email_delivery.missing_configuration() == expected


def test_missing_configuration_reports_all_invalid_fields_in_stable_order(smtp_settings):
    smtp_settings.SMTP_HOST = "  "
    smtp_settings.SMTP_FROM = "bad-address"
    smtp_settings.SMTP_PORT = "invalid"
    smtp_settings.SMTP_USERNAME = "mailer"
    assert email_delivery.missing_configuration() == [
        "SMTP_HOST",
        "SMTP_FROM",
        "SMTP_PORT",
        "SMTP_USERNAME and SMTP_PASSWORD",
    ]
