import json
from typing import Any

import httpx
import pytest

from app.services.websocket.persistence import (
    STATE_SAVE_FAILED_MESSAGE,
    store_state_with_retry,
)
from tests.helpers.supabase_storage import mock_storage


class _WebSocketRecorder:
    def __init__(self, fail_send: bool = False) -> None:
        self.fail_send = fail_send
        self.messages: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        if self.fail_send:
            raise RuntimeError("socket closed")
        self.messages.append(payload)


class _StorageRecorder:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls: list[dict[str, Any]] = []

    async def store_state(
        self,
        _state_data: dict[str, Any],
        **kwargs: Any,
    ) -> str:
        self.calls.append(kwargs)
        if len(self.calls) <= self.failures:
            raise RuntimeError("database unavailable")
        return kwargs.get("adventure_id") or kwargs["new_adventure_id"]


@pytest.mark.asyncio
async def test_existing_state_save_retries_then_succeeds() -> None:
    storage = _StorageRecorder(failures=2)
    websocket = _WebSocketRecorder()

    state_id = await store_state_with_retry(
        storage,
        websocket,
        {"chapters": []},
        operation="chapter progress save",
        adventure_id="adventure-id",
        retry_delay_seconds=0,
    )

    assert state_id == "adventure-id"
    assert len(storage.calls) == 3
    assert websocket.messages == []


@pytest.mark.asyncio
async def test_new_state_save_reuses_preallocated_id_across_retries() -> None:
    storage = _StorageRecorder(failures=1)
    websocket = _WebSocketRecorder()

    state_id = await store_state_with_retry(
        storage,
        websocket,
        {"chapters": []},
        operation="initial adventure save",
        retry_delay_seconds=0,
    )

    generated_ids = {call["new_adventure_id"] for call in storage.calls}
    assert generated_ids == {state_id}
    assert len(storage.calls) == 2
    assert websocket.messages == []


@pytest.mark.asyncio
async def test_preallocated_guest_retry_cannot_merge_over_existing_progress() -> None:
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=[{"id": "preallocated-id"}])

    with mock_storage(handle) as storage:
        state_id = await storage.store_state(
            {"chapters": [], "metadata": {"client_uuid": "guest-client"}},
            new_adventure_id="preallocated-id",
        )
    assert state_id == "preallocated-id"
    (request,) = requests
    assert "resolution=merge-duplicates" not in request.headers["Prefer"]
    assert request.url.path == "/rest/v1/rpc/start_adventure"
    assert request.url.params["select"] == "id"
    record = json.loads(request.content)["adventure"]
    assert record["id"] == "preallocated-id"
    assert record["user_id"] is None
    assert record["client_uuid"] == "guest-client"


@pytest.mark.asyncio
async def test_terminal_state_save_failure_notifies_client() -> None:
    storage = _StorageRecorder(failures=3)
    websocket = _WebSocketRecorder()

    state_id = await store_state_with_retry(
        storage,
        websocket,
        {"chapters": []},
        operation="chapter progress save",
        adventure_id="adventure-id",
        retry_delay_seconds=0,
    )

    assert state_id is None
    assert len(storage.calls) == 3
    assert websocket.messages == [
        {
            "type": "save_failed",
            "message": STATE_SAVE_FAILED_MESSAGE,
            "retryable": True,
        }
    ]


@pytest.mark.asyncio
async def test_terminal_failure_tolerates_closed_socket() -> None:
    storage = _StorageRecorder(failures=3)
    websocket = _WebSocketRecorder(fail_send=True)

    state_id = await store_state_with_retry(
        storage,
        websocket,
        {"chapters": []},
        operation="chapter progress save",
        adventure_id="adventure-id",
        retry_delay_seconds=0,
    )

    assert state_id is None
    assert len(storage.calls) == 3
