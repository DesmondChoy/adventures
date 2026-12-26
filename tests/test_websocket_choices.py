"""Exercise the real choice dispatcher and save loop with a resumed lesson."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import WebSocket, WebSocketDisconnect

from app.models.story import (
    AdventureState,
    ChapterContent,
    ChapterData,
    LessonResponse,
    StoryChoice,
    StoryResponse,
)
from app.routers import websocket_router
from app.services.adventure_state_manager import AdventureStateManager
from app.services.websocket import choice_processor, stream_handler
from app.services.websocket.content_generator import create_lesson_choices


def _story(number: int) -> ChapterContent:
    return ChapterContent(
        content="A fork in the road.",
        choices=[
            StoryChoice(text=text, next_chapter=f"chapter_{number}_{index}")
            for index, text in enumerate(("Left", "Right", "Back"))
        ],
    )


@pytest.fixture
def lesson() -> AdventureState:
    question = {
        "question": "Which planet has rings?",
        "answers": [
            {"text": "Saturn", "is_correct": True},
            {"text": "Mars", "is_correct": False},
        ],
    }
    return AdventureState(
        current_chapter_id="chapter_1_0",
        planned_chapter_types=[
            "story",
            "lesson",
            "story",
            "story",
            "story",
            "conclusion",
        ],
        story_length=6,
        chapters=[
            ChapterData(
                chapter_number=1,
                chapter_type="story",
                content=_story(1).content,
                chapter_content=_story(1),
                response=StoryResponse(chosen_path="chapter_1_0", choice_text="Left"),
            ),
            ChapterData(
                chapter_number=2,
                chapter_type="lesson",
                content="Choose a planet.",
                chapter_content=ChapterContent(
                    content="Choose a planet.", choices=create_lesson_choices(question)
                ),
                question=question,
            ),
        ],
    )


@pytest.mark.parametrize(
    "valid",
    [
        {"chapter_number": 2, "id": "correct", "text": "Saturn"},
        {"chosen_path": "correct", "choice_text": "Saturn"},
    ],
    ids=["reader", "simulation"],
)
async def test_replayed_choice_cannot_answer_next_chapter(monkeypatch, lesson, valid):
    manager = AdventureStateManager()
    storage = AsyncMock()
    adventure_id = str(uuid4())
    storage.get_adventure_record.return_value = {
        "state_data": lesson.model_dump(mode="json")
    }
    storage.store_state.return_value = adventure_id
    generation = AsyncMock(return_value=("More story", None, _story(3)))
    telemetry = AsyncMock()
    monkeypatch.setattr(websocket_router, "AdventureStateManager", lambda: manager)
    monkeypatch.setattr(websocket_router, "StateStorageService", lambda: storage)
    monkeypatch.setattr(websocket_router, "TelemetryService", object)
    monkeypatch.setattr(websocket_router, "stream_chapter_content", AsyncMock())
    monkeypatch.setattr(choice_processor, "_telemetry_service", telemetry)
    monkeypatch.setattr(
        stream_handler, "stream_chapter_with_live_generation", generation
    )

    choices = iter(
        [
            {"chapter_number": 1, "id": "chapter_1_0", "text": "Left"},
            valid,
            valid,
        ]
    )
    observations = []

    async def receive():
        state = manager.get_current_state()
        observations.append(
            (
                len(state.chapters),
                len(state.lesson_questions),
                generation.await_count,
                storage.store_state.await_count,
                telemetry.log_event.await_count,
            )
        )
        choice = next(choices, None)
        if choice is None:
            raise WebSocketDisconnect()
        # Even a stale client snapshot should permit a valid current action.
        return {"state": {"chapters": [{"chapter_number": 1}]}, "choice": choice}

    websocket = AsyncMock(spec=WebSocket)
    websocket.client.host = "choice-test"
    websocket.receive_json.side_effect = receive
    await websocket_router.story_websocket(
        websocket, "clockwork_sky_city", "Astronomy", None, None, None, adventure_id
    )

    assert observations == [
        (2, 0, 0, 0, 0),
        (2, 0, 0, 0, 0),  # Chapter 1 replay while Chapter 2 is waiting.
        (3, 1, 1, 1, 1),  # One valid answer.
        (3, 1, 1, 1, 1),  # Duplicate while Chapter 3 is waiting.
    ]
    state = manager.get_current_state()
    assert state.correct_lesson_answers == 1
    assert state.chapters[-1].response is None


@pytest.mark.parametrize(
    "choice",
    [
        {"chapter_number": 1, "id": "correct", "text": "Saturn"},
        {"chapter_number": None, "id": "correct", "text": "Saturn"},
        {"chapter_number": 2, "id": "wrong2", "text": "Saturn"},
        {"chosen_path": "unknown", "choice_text": "Saturn"},
        {"chosen_path": "correct", "choice_text": "Old answer"},
    ],
)
async def test_choice_must_match_server_chapter_and_option(monkeypatch, lesson, choice):
    await _assert_ignored(monkeypatch, lesson, choice)


async def test_answered_lesson_cannot_be_graded_again(monkeypatch, lesson):
    chapter = lesson.chapters[-1]
    chapter.response = LessonResponse(
        question=chapter.question, chosen_answer="Mars", is_correct=False
    )
    await _assert_ignored(
        monkeypatch, lesson, {"chapter_number": 2, "id": "correct", "text": "Saturn"}
    )


async def _assert_ignored(monkeypatch, state, choice):
    manager = AdventureStateManager()
    manager.state = state
    before = state.model_dump()
    generation = AsyncMock(return_value=(None, None, False, False))
    monkeypatch.setattr(choice_processor, "_generate_and_append_chapter", generation)
    monkeypatch.setattr(choice_processor, "_telemetry_service", AsyncMock())
    await websocket_router.process_choice(
        manager, choice, "clockwork_sky_city", "Astronomy", AsyncMock(spec=WebSocket)
    )
    assert state.model_dump() == before
    generation.assert_not_awaited()
