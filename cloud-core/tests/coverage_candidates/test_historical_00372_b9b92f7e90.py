import asyncio
import json
import queue
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.api.v1 import chat


@pytest.mark.parametrize("idle_polls", [1, 2])
def test_ask_stream_emits_keep_alive_and_resumes_delivery(monkeypatch, idle_polls):
    polls = []

    class QueueWithInitialTimeouts(queue.Queue):
        def get(self, block=True, timeout=None):
            polls.append(timeout)
            if len(polls) <= idle_polls:
                raise queue.Empty
            try:
                return super().get(block=block, timeout=2)
            except queue.Empty as exc:
                raise AssertionError("Chat worker did not enqueue the next stream item") from exc

    conversation_id = uuid4()
    conversation = SimpleNamespace(state="active")
    user = SimpleNamespace(id=uuid4(), organization_id=uuid4())
    db = object()
    body = chat.Ask(question="Can you explain this topic?")
    stored_message = object()
    accepted = {"question": body.question}
    message_out = {"id": str(uuid4()), "role": "assistant", "content": "A grounded answer."}

    def ask_with_progress(session, *, on_event, **kwargs):
        on_event("accepted", accepted)
        return stored_message

    ask = Mock(side_effect=ask_with_progress)
    serialize = Mock(return_value=message_out)
    lookup = Mock(return_value=conversation)
    monkeypatch.setattr(chat.svc, "get_conversation", lookup)
    monkeypatch.setattr(chat.svc, "ask", ask)
    monkeypatch.setattr(chat.svc, "message_out", serialize)

    # The route constructs its queue before the response body is consumed.
    with monkeypatch.context() as patch:
        patch.setattr(queue, "Queue", QueueWithInitialTimeouts)
        response = chat.ask_stream(conversation_id, body, user=user, db=db)

    assert response.status_code == 200
    assert response.media_type == "text/event-stream"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"

    async def read_stream():
        iterator = response.body_iterator.__aiter__()
        for poll_count in range(1, idle_polls + 1):
            assert await iterator.__anext__() == ": keep-alive\n\n"
            assert polls == [10] * poll_count

        for expected_name, expected_payload in [("accepted", accepted), ("message", message_out)]:
            chunk = await iterator.__anext__()
            event_line, data_line, terminator = chunk.split("\n", 2)
            assert event_line == f"event: {expected_name}"
            assert data_line.startswith("data: ")
            assert json.loads(data_line[len("data: "):]) == expected_payload
            assert terminator == "\n"

        with pytest.raises(StopAsyncIteration):
            await iterator.__anext__()

    asyncio.run(read_stream())

    assert polls == [10] * (idle_polls + 3)
    lookup.assert_called_once_with(
        db, organization_id=user.organization_id, user_id=user.id, conversation_id=conversation_id
    )
    ask.assert_called_once_with(
        db,
        convo=conversation,
        user=user,
        question=body.question,
        attachments=body.attachments,
        client_request_id=body.client_request_id,
        graph_view_id=body.graph_view_id,
        on_event=ask.call_args.kwargs["on_event"],
    )
    serialize.assert_called_once_with(db, stored_message)
