"""Exercise chapter retries through the WebSocket router and both choice handlers."""

from functools import partial
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import WebSocket, WebSocketDisconnect
from openai import AuthenticationError, PermissionDeniedError

from app.models.story import (
    AdventureState,
    ChapterContent,
    ChapterData,
    ChapterType,
    StoryChoice,
)
from app.routers import websocket_router
from app.services import character_sheet
from app.services.adventure_state_manager import AdventureStateManager
from app.services.llm import providers
from app.services.llm.chapter_output import GeneratedChapter
from app.services.websocket import (
    choice_processor,
    content_generator,
    image_generator,
    stream_handler,
)

VALID = GeneratedChapter(
    content="Mira spotted a hidden trail.",
    choices=("Follow the trail", "Consult the map", "Return home"),
)
INVALID = GeneratedChapter(content="This story is missing its choices.")


@pytest.fixture
def generate(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    provider = AsyncMock()
    provider.generate_structured_chapter.return_value = VALID
    monkeypatch.setattr(content_generator, "_llm_service", provider)
    return provider.generate_structured_chapter


@pytest.fixture(params=["start", "next"])
def turn(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    manager = AdventureStateManager()
    state = AdventureState(
        current_chapter_id="start",
        planned_chapter_types=[
            ChapterType.STORY,
            ChapterType.STORY,
            ChapterType.CONCLUSION,
        ],
        story_length=3,
    )
    manager.state = state
    choice = {"id": "start"}
    if request.param == "next":
        previous = ChapterContent(
            content="Mira found a map.",
            choices=[
                StoryChoice(text=text, next_chapter=str(i))
                for i, text in enumerate(VALID.choices)
            ],
        )
        state.chapters.append(
            ChapterData(
                chapter_number=1,
                chapter_type=ChapterType.STORY,
                chapter_content=previous,
                content=previous.content,
            )
        )
        choice = {"id": "0", "text": previous.choices[0].text}

    websocket = AsyncMock(spec=WebSocket)
    websocket.client.host = "generation-test"
    websocket.receive_json.side_effect = [
        {"state": state.model_dump(mode="json"), "choice": choice},
        WebSocketDisconnect(),
    ]
    monkeypatch.setattr(websocket_router, "AdventureStateManager", lambda: manager)
    monkeypatch.setattr(websocket_router, "StateStorageService", object)
    monkeypatch.setattr(websocket_router, "TelemetryService", object)
    monkeypatch.setattr(choice_processor, "_telemetry_service", AsyncMock())
    monkeypatch.setattr(stream_handler, "_telemetry_service", AsyncMock())
    monkeypatch.setattr(character_sheet, "start_character_sheet_task", Mock())
    monkeypatch.setattr(
        image_generator, "generate_agency_images", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        image_generator, "generate_chapter_image", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(stream_handler, "execute_deferred_task_factories", AsyncMock())
    monkeypatch.setattr(stream_handler, "WORD_DELAY", 0)
    monkeypatch.setattr(stream_handler, "PARAGRAPH_DELAY", 0)
    return state, websocket


async def _play(websocket: WebSocket) -> None:
    await websocket_router.story_websocket(
        websocket=websocket,
        story_category="clockwork_sky_city",
        lesson_topic="Astronomy",
        client_uuid=None,
        difficulty=None,
        token=None,
        resume_adventure_id=None,
    )


def _frames(websocket: AsyncMock) -> list[str]:
    return [call.args[0]["type"] for call in websocket.send_json.await_args_list]


@pytest.mark.parametrize("failure", ["invalid", "timeout", "unauthorized", "forbidden"])
async def test_failed_choice_has_one_generation_budget(turn, generate, failure):
    state, websocket = turn
    before = len(state.chapters)
    if failure == "invalid":
        generate.return_value = INVALID
    elif failure == "timeout":
        generate.side_effect = TimeoutError("provider unavailable")
    else:
        error, status = (
            (AuthenticationError, 401)
            if failure == "unauthorized"
            else (PermissionDeniedError, 403)
        )
        response = httpx.Response(
            status, request=httpx.Request("POST", "https://example.test")
        )
        generate.side_effect = error("access denied", response=response, body=None)

    await _play(websocket)

    expected = 3 if failure in ("invalid", "timeout") else 1
    assert generate.await_count == expected
    assert len(state.chapters) == before
    assert _frames(websocket) == ["adventure_status", "chapter_update", "error"]
    failure = websocket.send_json.await_args.args[0]
    assert failure["code"] == "generation_failed"
    assert "retry_action" not in failure
    websocket.send_text.assert_not_awaited()
    websocket.close.assert_awaited_once_with(code=1000)


async def test_transient_provider_errors_stop_after_three_http_requests(
    turn, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, websocket = turn
    unavailable = Mock(
        side_effect=lambda request: httpx.Response(
            503, headers={"retry-after-ms": "1"}, json={"error": {"message": "busy"}}
        )
    )
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(content_generator, "_llm_service", None)
    monkeypatch.setattr(providers, "build_prompt", lambda **kwargs: ("system", "story"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as http:
        monkeypatch.setattr(
            providers,
            "AsyncOpenAI",
            partial(
                providers.AsyncOpenAI, http_client=http, base_url="https://example.test"
            ),
        )
        await _play(websocket)

    assert unavailable.call_count == 3


@pytest.mark.parametrize("stage", ["chapter_update", "prose"])
async def test_disconnect_ends_choice_without_another_request_or_send(
    turn, generate, stage
):
    state, websocket = turn
    before = len(state.chapters)
    if stage == "chapter_update":
        websocket.send_json.side_effect = [None, WebSocketDisconnect()]
    else:
        websocket.send_text.side_effect = [None, WebSocketDisconnect()]

    await _play(websocket)

    assert generate.await_count == (0 if stage == "chapter_update" else 1)
    assert websocket.send_text.await_count == (0 if stage == "chapter_update" else 2)
    assert _frames(websocket) == ["adventure_status", "chapter_update"]
    assert len(state.chapters) == before
    websocket.close.assert_not_awaited()


async def test_append_failure_after_choices_never_replays_generation(
    turn, generate, monkeypatch
):
    state, websocket = turn
    before = len(state.chapters)
    monkeypatch.setattr(
        stream_handler,
        "create_and_append_chapter_direct",
        AsyncMock(side_effect=RuntimeError("append failed")),
    )

    await _play(websocket)

    generate.assert_awaited_once()
    assert _frames(websocket) == [
        "adventure_status",
        "chapter_update",
        "replace_content",
        "choices",
        "error",
    ]
    assert websocket.send_json.await_args.args[0]["code"] == "generation_failed"
    assert len(state.chapters) == before


async def test_recovery_on_last_attempt_streams_and_appends_once(turn, generate):
    state, websocket = turn
    before = len(state.chapters)
    generate.side_effect = [TimeoutError(), INVALID, VALID]

    await _play(websocket)

    assert generate.await_count == 3
    assert len(state.chapters) == before + 1
    assert len(state.chapters[-1].chapter_content.choices) == 3
    assert _frames(websocket) == [
        "adventure_status",
        "chapter_update",
        "replace_content",
        "choices",
        "hide_loader",
    ]


async def test_start_without_a_socket_generates_once_and_returns_unstreamed_content(
    generate,
):
    manager = AdventureStateManager()
    state = AdventureState(
        current_chapter_id="start", planned_chapter_types=[ChapterType.STORY]
    )
    manager.state = state

    content, question, complete, streamed = await choice_processor.process_start_choice(
        state, manager, "clockwork_sky_city", "Astronomy"
    )

    generate.assert_awaited_once()
    assert content == state.chapters[0].chapter_content
    assert question is None
    assert not complete
    assert not streamed
