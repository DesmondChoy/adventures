"""Exercise mutation response projection through the real Supabase SDK."""

import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.auth.dependencies import get_current_user_id
from app.routers import summary_router
from app.services.summary import SummaryService
from app.services.websocket.persistence import store_state_with_retry
from tests.helpers.supabase_storage import storage_for

ADVENTURE_ID = "00000000-0000-0000-0000-000000000010"
USER_ID = UUID("00000000-0000-0000-0000-000000000001")


@pytest.mark.parametrize("insert_status", [201, 403])
def test_http_import_never_abandons_an_active_adventure(insert_status):
    requests = []
    imported_id = "00000000-0000-0000-0000-000000000011"

    def handle(request):
        requests.append(request)
        if request.method in ("GET", "PATCH"):
            return httpx.Response(200, json=[{"id": ADVENTURE_ID}])
        if insert_status == 403:
            return httpx.Response(403, json={"code": "42501", "message": "denied"})
        return httpx.Response(201, json=[{"id": imported_id}])

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        service = SummaryService(storage_for(http_client))
        app = FastAPI()
        app.include_router(summary_router.router, prefix="/adventure")
        app.dependency_overrides[get_current_user_id] = lambda: USER_ID
        app.dependency_overrides[summary_router.get_summary_service] = lambda: service
        with TestClient(app) as client:
            response = client.post(
                "/adventure/api/store-adventure-state",
                json={"chapters": [{"chapter_type": "conclusion", "content": "End"}]},
            )

    assert [request.method for request in requests] == ["POST"]
    assert json.loads(requests[0].content)["is_complete"] is True
    if insert_status == 201:
        assert response.json() == {"state_id": imported_id}
    else:
        assert response.status_code == 500


@pytest.mark.parametrize("mode", ["update", "insert", "upsert"])
@pytest.mark.parametrize("outcome", ["success", "empty", "denied", "transport"])
@pytest.mark.parametrize("chapter_type", ["story", "conclusion"])
async def test_projected_writes_preserve_payload_ownership_results_and_errors(mode, outcome, chapter_type):
    state = {"chapters": [{"chapter_number": 10, "chapter_type": chapter_type, "content": "Saved text"}],
             "metadata": {"story_category": "forest", "lesson_topic": "History", "client_uuid": "guest-id"}}
    original = deepcopy(state)
    requests = []
    response_sizes = []

    def handle(request):
        requests.append(request)
        assert request.headers["apikey"] == "sb_secret_test-only"
        assert request.url.params["select"] == "id"
        if outcome == "denied":
            return httpx.Response(403, json={"code": "42501", "message": "permission denied"})
        if outcome == "transport":
            raise httpx.ConnectError("network unavailable", request=request)
        response = httpx.Response(200, json=[{"id": ADVENTURE_ID}] if outcome == "success" else [])
        response_sizes.append(len(response.content))
        return response

    kwargs = {"user_id": USER_ID}
    if mode == "update":
        kwargs["adventure_id"] = ADVENTURE_ID
    elif mode == "upsert":
        kwargs["new_adventure_id"] = ADVENTURE_ID
    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        service = storage_for(http_client)
        if outcome == "success":
            assert await service.store_state(state, **kwargs) == ADVENTURE_ID
        elif outcome == "empty":
            with pytest.raises(ValueError) as error:
                await service.store_state(state, **kwargs)
            expected = (f"Failed to update adventure {ADVENTURE_ID}" if mode == "update"
                        else "Failed to store state: No data returned from Supabase")
            assert str(error.value) == expected
        elif outcome == "denied":
            with pytest.raises(APIError, match="permission denied"):
                await service.store_state(state, **kwargs)
        else:
            with pytest.raises(httpx.ConnectError, match="network unavailable"):
                await service.store_state(state, **kwargs)

    assert state == original
    request, = requests
    starts_game = mode != "update" and chapter_type == "story"
    assert request.url.path == (
        "/rest/v1/rpc/start_adventure" if starts_game else "/rest/v1/adventures"
    )
    assert request.method == ("PATCH" if mode == "update" else "POST")
    payload = json.loads(request.content)
    if starts_game:
        payload = payload["adventure"]
    assert payload["state_data"] == original
    assert payload["completed_chapter_count"] == 1
    assert payload["is_complete"] is (chapter_type == "conclusion")
    assert payload["user_id"] == str(USER_ID)
    assert payload["client_uuid"] == "guest-id"
    preferences = set(request.headers["Prefer"].split(","))
    assert "return=representation" in preferences
    if mode == "update":
        assert request.url.params["id"] == f"eq.{ADVENTURE_ID}"
        assert request.url.params["user_id"] == f"eq.{USER_ID}"
    else:
        assert payload["story_category"] == "forest"
        assert payload["lesson_topic"] == "History"
    if mode == "upsert":
        assert payload["id"] == ADVENTURE_ID
        if not starts_game:
            assert request.url.params["on_conflict"] == "id"
            assert {"missing=default", "resolution=merge-duplicates"} <= preferences
    if response_sizes:
        assert max(response_sizes) <= 49


async def test_projected_creation_retry_keeps_one_preallocated_id():
    writes = []
    notifications = []

    async def send_json(payload):
        notifications.append(payload)

    def handle(request):
        assert request.url.params["select"] == "id"
        payload = json.loads(request.content)
        writes.append(payload.get("adventure", payload))
        if len(writes) == 1:
            return httpx.Response(503, json={"code": "503", "message": "temporarily unavailable"})
        return httpx.Response(200, json=[{"id": writes[-1]["id"]}])

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        result = await store_state_with_retry(
            storage_for(http_client), SimpleNamespace(send_json=send_json),
            {"chapters": [], "metadata": {}}, operation="projection retry",
            retry_delay_seconds=0,
        )
    assert len(writes) == 2
    assert writes[0] == writes[1]
    assert result == writes[0]["id"]
    assert notifications == []


async def test_adventure_record_includes_completion_for_summary_display():
    def handle(request):
        fields = request.url.params["select"].split(",")
        return httpx.Response(
            200, json=[{field: field == "is_complete" for field in fields}]
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        record = await storage_for(client).get_adventure_record(ADVENTURE_ID)
    assert record["is_complete"] is True


async def test_abandon_at_conclusion_does_not_unlock_memory_lane(monkeypatch):
    """The same completed flag is set on abandon and on a successful final save."""
    from unittest.mock import AsyncMock, MagicMock

    from app.auth.dependencies import get_current_user_id_optional
    from app.services.summary import service

    row = {"id": ADVENTURE_ID, "user_id": str(USER_ID)}

    def handle(request):
        if request.method == "PATCH":
            row.update(json.loads(request.content))
            return httpx.Response(200, json=[{"id": ADVENTURE_ID}])
        return httpx.Response(200, json=[row])

    telemetry = MagicMock()
    telemetry.get_adventure_total_duration = AsyncMock(return_value="8 mins")
    monkeypatch.setattr(summary_router, "get_telemetry_service", lambda: telemetry)
    monkeypatch.setattr(service, "get_telemetry_service", lambda: telemetry)
    state = {
        "chapters": [
            {"chapter_number": 1, "chapter_type": "conclusion", "content": "End"}
        ],
        "story_length": 1,
    }
    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        storage = storage_for(http_client)
        await storage.store_state(
            state,
            adventure_id=ADVENTURE_ID,
            user_id=USER_ID,
            explicit_is_complete=False,
        )
        assert await storage.abandon_adventure(ADVENTURE_ID, USER_ID)
        assert row["is_complete"] is True
        app = FastAPI()
        app.include_router(summary_router.router, prefix="/adventure")
        app.dependency_overrides[get_current_user_id_optional] = lambda: USER_ID
        app.dependency_overrides[summary_router.get_summary_service] = lambda: (
            SummaryService(storage)
        )
        with TestClient(app) as client:
            url = f"/adventure/api/adventure-summary?state_id={ADVENTURE_ID}"
            assert client.get(url).status_code == 400
            await storage.store_state(
                state,
                adventure_id=ADVENTURE_ID,
                user_id=USER_ID,
                explicit_is_complete=True,
            )
            assert client.get(url).status_code == 200


async def test_legacy_summary_restores_topic_from_adventure_columns():
    row = {
        "id": ADVENTURE_ID,
        "user_id": str(USER_ID),
        "client_uuid": None,
        "is_complete": True,
        "story_category": "clockwork_sky_city",
        "lesson_topic": "Astronomy",
        "state_data": {
            "story_length": 1,
            "chapters": [
                {"chapter_number": 1, "chapter_type": "conclusion", "content": "End"}
            ],
        },
    }

    def handle(request):
        fields = request.url.params["select"].split(",")
        return httpx.Response(200, json=[{field: row[field] for field in fields}])

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        record = await storage_for(client).get_adventure_record(ADVENTURE_ID)
    original = deepcopy(record)
    state = await SummaryService.reconstruct_summary_state(record)
    assert state.metadata["lesson_topic"] == "Astronomy"
    assert state.metadata["story_category"] == "clockwork_sky_city"
    assert record == original
