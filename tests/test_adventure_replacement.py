"""Replacement and resume behavior through the actual PostgREST client."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException
from postgrest.exceptions import APIError

from app.routers import web
from app.services.websocket.persistence import store_state_with_retry
from tests.helpers.supabase_storage import mock_storage

OWNER = UUID("00000000-0000-0000-0000-000000000001")
PRIOR_ID = "00000000-0000-0000-0000-000000000002"
START = {"chapters": [], "metadata": {"story_category": "jade_mountain"}}


def denied():
    return httpx.Response(
        403, json={"code": "42501", "message": "denied", "hint": None, "details": None}
    )


async def test_three_failed_creates_keep_the_prior_adventure_resumable():
    previous = {"id": PRIOR_ID, "is_complete": False}
    attempts = []

    def handle(request):
        if request.method == "POST":
            data = json.loads(request.content)
            attempts.append(data.get("adventure", data))
            return denied()
        assert request.url.params["user_id"] == f"eq.{OWNER}"
        assert request.url.params["is_complete"] == "eq.false"
        if request.method == "PATCH":
            previous.update(json.loads(request.content))
            return httpx.Response(200, json=[previous])
        return httpx.Response(200, json=[] if previous["is_complete"] else [previous])

    with mock_storage(handle) as storage:
        result = await store_state_with_retry(
            storage,
            AsyncMock(),
            START,
            user_id=OWNER,
            operation="initial adventure save",
            retry_delay_seconds=0,
        )
        assert result is None
        assert len(attempts) == 3
        assert len({attempt["id"] for attempt in attempts}) == 1
        assert await storage.get_user_current_adventure_for_resume(OWNER) == {
            "id": PRIOR_ID,
            "is_complete": False,
        }


async def test_failed_prior_lookup_cannot_pass_as_empty_and_retry_reuses_id():
    replacement_id = str(uuid4())
    denied_lookup = True
    requests = []

    def handle(request):
        requests.append(request)
        # Deny a standalone list read or the same step inside the transaction.
        if denied_lookup and (request.method == "GET" or "/rpc/" in request.url.path):
            return denied()
        return httpx.Response(200, json=[{"id": replacement_id}])

    with mock_storage(handle) as storage:
        with pytest.raises(APIError, match="denied"):
            await storage.store_state(
                START, user_id=OWNER, new_adventure_id=replacement_id
            )
        denied_lookup = False
        result = await storage.store_state(
            START, user_id=OWNER, new_adventure_id=replacement_id
        )

    assert result == replacement_id
    assert len(requests) == 2
    assert requests[0].content == requests[1].content
    for request in requests:
        assert request.url.path == "/rest/v1/rpc/start_adventure"
        payload = json.loads(request.content)["adventure"]
        assert payload["id"] == replacement_id
        assert payload["user_id"] == str(OWNER)


@pytest.mark.parametrize("guest", [False, True])
async def test_failed_resume_lookup_surfaces_to_selection_and_socket(guest):
    def handle(request):
        assert request.method == "GET"
        return denied()

    with mock_storage(handle) as storage:
        request = SimpleNamespace(session={})
        with pytest.raises(HTTPException) as exc:
            if guest:
                await web.get_active_adventure_by_client_uuid_api(
                    request, "client", OWNER, storage
                )
            else:
                await web.get_user_current_adventure_api(request, OWNER, storage)
        assert exc.value.status_code == 500
        with pytest.raises(APIError, match="denied"):
            await storage.get_active_adventure_id(
                user_id=None if guest else OWNER, client_uuid="client"
            )


async def test_empty_owned_lookup_never_falls_back_to_client_uuid():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=[])

    with mock_storage(handle) as storage:
        assert (
            await storage.get_active_adventure_id(user_id=OWNER, client_uuid="client")
            is None
        )

    (request,) = requests
    assert request.url.params["user_id"] == f"eq.{OWNER}"
    assert "client_uuid" not in request.url.params


async def test_explicit_abandonment_remains_scoped_to_incomplete_owned_rows():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=[{"id": PRIOR_ID}])

    with mock_storage(handle) as storage:
        assert await storage.abandon_adventure(PRIOR_ID, OWNER)
    (request,) = requests
    assert request.method == "PATCH"
    assert dict(request.url.params) == {
        "id": f"eq.{PRIOR_ID}",
        "user_id": f"eq.{OWNER}",
        "is_complete": "eq.false",
    }
    assert json.loads(request.content) == {"is_complete": True}


async def test_old_socket_cannot_reopen_a_retired_adventure_with_a_checkpoint():
    retired = {"id": PRIOR_ID, "user_id": str(OWNER), "is_complete": True}

    def handle(request):
        assert request.method == "PATCH"
        assert request.url.params["id"] == f"eq.{PRIOR_ID}"
        assert request.url.params["user_id"] == f"eq.{OWNER}"
        if (
            request.url.params.get("is_complete") == "eq.false"
            and retired["is_complete"]
        ):
            return httpx.Response(200, json=[])
        retired.update(json.loads(request.content))
        return httpx.Response(200, json=[{"id": PRIOR_ID}])

    with mock_storage(handle) as storage:
        with pytest.raises(ValueError, match="Failed to update adventure"):
            await storage.store_state(
                START, adventure_id=PRIOR_ID, user_id=OWNER, explicit_is_complete=False
            )
        assert retired["is_complete"] is True

        # A retry of the final write may already have committed.
        final = {"chapters": [{"chapter_type": "conclusion", "content": "End"}]}
        assert (
            await storage.store_state(
                final, adventure_id=PRIOR_ID, user_id=OWNER, explicit_is_complete=True
            )
            == PRIOR_ID
        )
        assert retired["is_complete"] is True
