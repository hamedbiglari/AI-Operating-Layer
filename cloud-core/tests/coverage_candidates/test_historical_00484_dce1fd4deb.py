"""Regression coverage for user reply support-dialogue dispatch."""
from __future__ import annotations


def test_user_reply_kicks_support_dialogue_when_vacation_reply_exists(
    client, db_session, register_org, monkeypatch,
):
    import app.api.v1.support as support

    events = []
    dialogue = {"kind": "vacation_reply"}

    monkeypatch.setattr(support, "_vacation_reply", lambda db, ticket, row: dialogue)
    monkeypatch.setattr(
        support,
        "_kick_support_dialogue",
        lambda db, payload: events.append(("dialogue", db, payload)),
    )
    monkeypatch.setattr(
        support,
        "_kick_email_outbox",
        lambda: events.append(("email", None, None)),
    )
    monkeypatch.setattr(support, "_kick_channel_outbox", lambda: None)

    owner = register_org()
    created = client.post(
        "/api/v1/support/tickets",
        headers=owner["headers"],
        json={
            "subject": "Vacation support reply",
            "category": "technical",
            "priority": "normal",
            "language": "en",
            "message": "Initial question.",
        },
    )
    assert created.status_code == 201, created.text
    ticket_id = created.json()["id"]

    events.clear()

    replied = client.post(
        f"/api/v1/support/tickets/{ticket_id}/messages",
        headers=owner["headers"],
        json={"body": "Following up while support is away."},
    )

    assert replied.status_code == 201, replied.text
    payload = replied.json()
    assert payload["author_kind"] == "user"
    assert payload["body"] == "Following up while support is away."

    assert [event[0] for event in events] == ["dialogue", "email"]
    assert events[0][1] is not None
    assert events[0][2] is dialogue

    transcript = client.get(
        f"/api/v1/support/tickets/{ticket_id}",
        headers=owner["headers"],
    )
    assert transcript.status_code == 200
    assert transcript.json()["message_total"] == 2
