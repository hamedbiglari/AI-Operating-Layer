"""Isolated contracts for WhatsApp message text and webhook verification."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.v1 import support_channels as api


WEBHOOK_PATH = "/support/webhooks/whatsapp"
VERIFY_TOKEN = "fixture-only-whatsapp-verification-token"


@pytest.fixture
def webhook_client():
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        pytest.param(
            {"type": "button", "button": {"text": "  Need a person\n", "payload": "agent"}},
            "Need a person",
            id="button-text-takes-precedence",
        ),
        pytest.param(
            {"type": "button", "button": {"text": "", "payload": "  agent\t"}},
            "agent",
            id="button-payload-fallback",
        ),
        pytest.param(
            {"type": "button", "button": {"text": " \t", "payload": "agent"}},
            None,
            id="button-whitespace-text-is-selected-then-trimmed",
        ),
        pytest.param({"type": "button"}, None, id="button-missing"),
        pytest.param({"type": "button", "button": None}, None, id="button-null"),
        pytest.param({"type": "button", "button": {}}, None, id="button-empty"),
        pytest.param(
            {"type": "interactive", "interactive": {"button_reply": {"title": "Need a person"}}},
            "Need a person",
            id="interactive-button-title",
        ),
        pytest.param(
            {"type": "interactive", "interactive": {"button_reply": {}, "list_reply": {"id": " help "}}},
            "help",
            id="interactive-list-id-fallback",
        ),
        pytest.param({"type": "interactive"}, None, id="interactive-missing"),
        pytest.param({"type": "text", "text": {"body": "  hello\n"}}, "hello", id="text-trimmed"),
        pytest.param({"type": "text", "text": {"body": " \t"}}, "", id="blank-text"),
        pytest.param({"type": "audio", "audio": {"caption": "ignored"}}, None, id="unsupported-type"),
    ],
)
def test_whatsapp_text(message, expected):
    assert api._whatsapp_text(message) == expected


@pytest.mark.parametrize("kind", ["image", "document", "video"])
def test_whatsapp_text_extracts_media_caption(kind):
    assert api._whatsapp_text({"type": kind, kind: {"caption": "  attached\n"}}) == "attached"
    assert api._whatsapp_text({"type": kind, kind: None}) == ""


@pytest.mark.parametrize("configured_token", [None, SecretStr(" \t")], ids=["unset", "blank"])
def test_verification_reports_unconfigured_token(webhook_client, monkeypatch, configured_token):
    monkeypatch.setattr(api.channels.settings, "WHATSAPP_VERIFY_TOKEN", configured_token)

    response = webhook_client.get(
        WEBHOOK_PATH,
        params={"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "proof"},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "WhatsApp webhook verification is not configured."}


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"hub.mode": "subscribe", "hub.verify_token": "wrong"}, id="wrong-token"),
        pytest.param({"hub.mode": "subscribe", "hub.verify_token": ""}, id="empty-token"),
        pytest.param({"hub.mode": "subscribe"}, id="missing-token"),
        pytest.param({"hub.mode": "unsubscribe", "hub.verify_token": VERIFY_TOKEN}, id="wrong-mode"),
        pytest.param({"hub.verify_token": VERIFY_TOKEN}, id="missing-mode"),
    ],
)
def test_verification_rejects_invalid_handshake(webhook_client, monkeypatch, params):
    monkeypatch.setattr(api.channels.settings, "WHATSAPP_VERIFY_TOKEN", SecretStr(VERIFY_TOKEN))

    response = webhook_client.get(WEBHOOK_PATH, params={**params, "hub.challenge": "proof"})

    assert response.status_code == 403
    assert response.json() == {"detail": "WhatsApp webhook verification failed."}


@pytest.mark.parametrize("challenge", ["proof", "  proof + & سلام\n", "", None])
def test_verification_echoes_challenge_verbatim(webhook_client, monkeypatch, challenge):
    monkeypatch.setattr(api.channels.settings, "WHATSAPP_VERIFY_TOKEN", SecretStr(VERIFY_TOKEN))
    params = {"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN}
    if challenge is not None:
        params["hub.challenge"] = challenge

    response = webhook_client.get(WEBHOOK_PATH, params=params)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.content == (challenge or "").encode("utf-8")
