from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.models.story import AdventureState
from app.routers import web

DEFAULT_STORY_LENGTH = int(AdventureState.model_fields["story_length"].default)


@pytest.mark.asyncio
@pytest.mark.parametrize("guest", [False, True], ids=["signed-in", "guest"])
async def test_current_adventure_returns_world_id_and_display_name(guest: bool) -> None:
    request = cast(Request, SimpleNamespace(session={}))
    user_id = uuid4()
    adventure = {
        "id": uuid4(),
        "story_category": "clockwork_sky_city",
        "lesson_topic": "Astronomy",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    storage = AsyncMock(spec=web.StateStorageService)
    if guest:
        storage.get_active_adventure_by_client_uuid_for_user.return_value = adventure
        result = await web.get_active_adventure_by_client_uuid_api(
            request, str(uuid4()), user_id, storage
        )
    else:
        storage.get_user_current_adventure_for_resume.return_value = adventure
        result = await web.get_user_current_adventure_api(request, user_id, storage)

    details = result.model_dump()["adventure"]
    assert details["story_category"] == "Clockwork Sky City"
    assert details["story_category_id"] == "clockwork_sky_city"
    assert details["lesson_topic"] == "Astronomy"


@pytest.mark.asyncio
@pytest.mark.parametrize("chapter", [0, DEFAULT_STORY_LENGTH + 1])
async def test_story_page_rejects_chapters_outside_state_limit(
    chapter: int,
) -> None:
    request = cast(
        Request,
        SimpleNamespace(session={"request_id": "test-request"}),
    )

    with pytest.raises(HTTPException) as exc_info:
        await web.story_page(request, chapter)

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_story_page_accepts_state_story_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = cast(
        Request,
        SimpleNamespace(session={"request_id": "test-request"}),
    )
    response = object()

    async def select_adventure(_request: Request) -> object:
        return response

    monkeypatch.setattr(web, "select_adventure", select_adventure)
    result = await web.story_page(request, DEFAULT_STORY_LENGTH)

    assert result is response
