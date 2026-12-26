"""Real HTTP + SQLite contract tests for the Memory Lane summary API."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user_id_optional
from app.models.story import (
    AdventureState,
    ChapterContent,
    ChapterData,
    ChapterType,
    StoryChoice,
)
from app.routers import summary_router
from app.services.summary import SummaryService
from tests.helpers.sqlite_state_storage import SQLiteAdventureStorage
from tests.utils.generate_test_state import generate_test_state


def _build_completed_state() -> AdventureState:
    choices = [
        StoryChoice(text=f"Choice {i}", next_chapter=f"path_{i}") for i in range(1, 4)
    ]
    return AdventureState(
        current_chapter_id="chapter-2",
        story_length=2,
        planned_chapter_types=[ChapterType.STORY, ChapterType.CONCLUSION],
        selected_narrative_elements={"settings": "Clockwork Sky City"},
        selected_sensory_details={
            "visuals": "Brass",
            "sounds": "Chimes",
            "smells": "Rain",
        },
        selected_theme="Curiosity",
        selected_moral_teaching="Keep asking questions",
        selected_plot_twist="The sky map unfolds",
        chapters=[
            ChapterData(
                chapter_number=1,
                content="The journey begins above the clouds.",
                chapter_type=ChapterType.STORY,
                chapter_content=ChapterContent(
                    content="The journey begins above the clouds.",
                    choices=choices,
                ),
            ),
            ChapterData(
                chapter_number=2,
                content="The adventure reaches its conclusion.",
                chapter_type=ChapterType.CONCLUSION,
                chapter_content=ChapterContent(
                    content="The adventure reaches its conclusion.",
                    choices=[],
                ),
            ),
        ],
        chapter_summaries=["The explorer begins.", "The explorer finishes."],
        summary_chapter_titles=["Cloud Harbor", "Home Again"],
        metadata={"story_category": "clockwork_sky_city", "lesson_topic": "Astronomy"},
    )


def _make_summary_app(
    storage: SQLiteAdventureStorage,
    current_user_id: UUID | None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(summary_router.router, prefix="/adventure")
    app.dependency_overrides[summary_router.get_summary_service] = lambda: (
        SummaryService(
            storage  # type: ignore[arg-type]
        )
    )
    app.dependency_overrides[get_current_user_id_optional] = lambda: current_user_id
    return app


def _stub_telemetry() -> MagicMock:
    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.gte.return_value = query
    query.execute.return_value = MagicMock(data=[{"id": "recent-event"}])
    telemetry = MagicMock()
    telemetry.supabase.table.return_value = query
    telemetry.log_event = AsyncMock()
    telemetry.get_adventure_total_duration = AsyncMock(return_value="8 mins")
    return telemetry


@pytest.fixture(autouse=True)
def _local_telemetry(monkeypatch):
    telemetry = _stub_telemetry()
    monkeypatch.setattr(
        "app.services.summary.service.get_telemetry_service", lambda: telemetry
    )
    monkeypatch.setattr(summary_router, "get_telemetry_service", lambda: telemetry)


@pytest.fixture
def sqlite_storage() -> Iterator[SQLiteAdventureStorage]:
    storage = SQLiteAdventureStorage()
    try:
        yield storage
    finally:
        storage.close()


async def test_raw_adventure_read_corrects_an_old_helium_lesson(
    sqlite_storage: SQLiteAdventureStorage,
) -> None:
    owner = uuid4()
    payload = _build_completed_state().model_dump(mode="json")
    old = {
        "question": "Why does helium make your voice sound squeaky when you breathe it in?",
        "explanation": "The effect is harmless.",
        "is_correct": True,
    }
    payload["lesson_questions"] = [old]
    state_id = await sqlite_storage.store_state(payload, user_id=owner)
    with TestClient(_make_summary_app(sqlite_storage, owner)) as client:
        response = client.get(f"/adventure/api/get-adventure-state/{state_id}")

    assert response.status_code == 200
    (lesson,) = response.json()["lesson_questions"]
    assert "never inhale helium" in lesson["explanation"].lower()
    assert lesson["is_correct"] is True
    assert (await sqlite_storage.get_state(state_id))["lesson_questions"] == [old]


@pytest.mark.parametrize("stale_field", ["chapters", "summary", "text"])
async def test_http_snapshot_cannot_replace_server_progress(
    sqlite_storage: SQLiteAdventureStorage, stale_field: str
) -> None:
    owner = uuid4()
    state = _build_completed_state()
    state_id = await sqlite_storage.store_state(
        state.model_dump(mode="json"), user_id=owner, explicit_is_complete=True
    )
    before = await sqlite_storage.get_adventure_record(state_id)
    stale = state.model_dump(mode="json")
    if stale_field == "chapters":
        stale["chapters"].pop()
    elif stale_field == "summary":
        stale["chapter_summaries"].clear()
    else:
        stale["chapters"][0]["content"] = "Older opening"

    with TestClient(_make_summary_app(sqlite_storage, owner)) as client:
        response = client.post(
            "/adventure/api/store-adventure-state",
            params={"adventure_id": state_id},
            json=stale,
        )

    assert await sqlite_storage.get_adventure_record(state_id) == before
    assert response.status_code == 409
    assert sqlite_storage.row_count() == 1


async def test_http_import_requires_authentication_and_an_omitted_id(
    sqlite_storage: SQLiteAdventureStorage,
) -> None:
    owner = uuid4()
    payload = _build_completed_state().model_dump(mode="json")
    url = "/adventure/api/store-adventure-state"
    with TestClient(_make_summary_app(sqlite_storage, None)) as client:
        assert client.post(url, json=payload).status_code == 401
    with TestClient(_make_summary_app(sqlite_storage, owner)) as client:
        response = client.post(url, json=payload)
        assert response.status_code == 200
        state_id = response.json()["state_id"]
        assert await sqlite_storage.is_adventure_owned_by_user(state_id, owner)
        assert (
            client.post(url, params={"adventure_id": ""}, json=payload).status_code
            == 422
        )
    with TestClient(_make_summary_app(sqlite_storage, uuid4())) as client:
        denied = client.post(url, params={"adventure_id": state_id}, json=payload)
        assert denied.status_code == 403
    assert sqlite_storage.row_count() == 1


@pytest.mark.parametrize(
    "chapters", [[], [{"chapter_type": "story"}], [{"chapter_type": "summary"}]]
)
def test_unfinished_http_import_cannot_displace_the_resumable_game(
    sqlite_storage: SQLiteAdventureStorage, chapters: list[dict]
) -> None:
    with TestClient(_make_summary_app(sqlite_storage, uuid4())) as client:
        response = client.post(
            "/adventure/api/store-adventure-state", json={"chapters": chapters}
        )
    assert response.status_code == 422
    assert sqlite_storage.row_count() == 0


@pytest.mark.asyncio
async def test_summary_http_endpoint_normalizes_duplicate_state_id_against_real_db(
    sqlite_storage: SQLiteAdventureStorage,
) -> None:
    state_id = "36d9319b-02c7-47c9-b0a4-99657dd99016"
    state = _build_completed_state()
    await sqlite_storage.store_state(
        state.model_dump(mode="json"),
        new_adventure_id=state_id,
        explicit_is_complete=True,
    )

    app = _make_summary_app(sqlite_storage, current_user_id=None)
    with TestClient(app) as client:
        response = client.get(
            f"/adventure/api/adventure-summary?state_id={state_id},{state_id}"
        )

    assert response.status_code == 200
    payload = response.json()
    assert [c["chapterType"] for c in payload["chapterSummaries"]] == [
        "story",
        "conclusion",
    ]
    assert payload["statistics"]["chaptersCompleted"] == 2


@pytest.mark.asyncio
async def test_summary_http_endpoint_enforces_owner_isolation_against_real_db(
    sqlite_storage: SQLiteAdventureStorage,
) -> None:
    owner_id = uuid4()
    other_user_id = uuid4()
    state_id = str(uuid4())
    await sqlite_storage.store_state(
        _build_completed_state().model_dump(mode="json"),
        new_adventure_id=state_id,
        user_id=owner_id,
        explicit_is_complete=True,
    )

    with TestClient(_make_summary_app(sqlite_storage, other_user_id)) as other_client:
        denied = other_client.get(
            f"/adventure/api/adventure-summary?state_id={state_id}"
        )
    with TestClient(_make_summary_app(sqlite_storage, None)) as guest_client:
        unauth = guest_client.get(
            f"/adventure/api/adventure-summary?state_id={state_id}"
        )
    with TestClient(_make_summary_app(sqlite_storage, owner_id)) as owner_client:
        allowed = owner_client.get(
            f"/adventure/api/adventure-summary?state_id={state_id}"
        )

    assert denied.status_code == 403
    assert unauth.status_code == 403
    assert allowed.status_code == 200
    assert allowed.json()["statistics"]["chaptersCompleted"] == 2


@pytest.fixture
def saved_game():
    return json.loads(Path("tests/memory_lane/chapter_10.json").read_text())


@pytest.fixture
def summary_client(sqlite_storage):
    with TestClient(_make_summary_app(sqlite_storage, None)) as client:
        yield client


@pytest.mark.parametrize(
    ("ending", "complete"),
    [
        ("opening", False),
        ("opening", True),
        ("conclusion", False),
        ("story", True),
        ("summary_without_conclusion", True),
    ],
)
async def test_summary_requires_completed_save_and_original_conclusion(
    sqlite_storage,
    summary_client,
    saved_game,
    ending,
    complete,
):
    chapters = saved_game["chapters"]
    if ending == "opening":
        del chapters[1:]
    elif ending == "story":
        chapters[-1]["chapter_type"] = "story"
    elif ending == "summary_without_conclusion":
        chapters[-1]["chapter_type"] = "summary"
    state_id = await sqlite_storage.store_state(
        saved_game, explicit_is_complete=complete
    )
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 400
    assert "statistics" not in response.json()
    raw = summary_client.get(f"/adventure/api/get-adventure-state/{state_id}")
    assert raw.json() == await sqlite_storage.get_state(state_id)
    assert raw.json()["chapters"] == chapters


@pytest.mark.parametrize(
    "damage",
    [
        "null_explanation",
        "missing_row",
        "invalid_row",
        "null_list",
        "compact_response",
        "response_only",
    ],
)
async def test_summary_recovers_real_answers_once_in_lesson_order(
    sqlite_storage,
    summary_client,
    saved_game,
    damage,
):
    rows = saved_game["lesson_questions"]
    expected_explanation = saved_game["chapters"][1]["question"]["explanation"]
    if damage == "null_explanation":
        rows[0]["explanation"] = None
    elif damage == "missing_row":
        rows.pop(1)
    elif damage == "invalid_row":
        rows[0] = None
    elif damage == "compact_response":
        rows.clear()
        for chapter in saved_game["chapters"]:
            if chapter["chapter_type"] == "lesson":
                del chapter["response"]["question"]
    elif damage == "response_only":
        del saved_game["lesson_questions"]
        for chapter in saved_game["chapters"]:
            if chapter["chapter_type"] == "lesson":
                del chapter["question"]
    else:
        saved_game["lesson_questions"] = None
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["statistics"] == {
        "chaptersCompleted": 10,
        "questionsAnswered": 3,
        "correctAnswers": 2,
        "timeSpent": "8 mins",
    }
    assert [
        (q["userAnswer"], q["isCorrect"]) for q in data["educationalQuestions"]
    ] == [
        ("The Sun", True),
        ("It makes its own light", False),
        ("Mars", True),
    ]
    assert data["educationalQuestions"][0]["explanation"] == expected_explanation
    assert data["educationalQuestions"][1]["correctAnswer"] == "It reflects sunlight"
    assert await sqlite_storage.get_state(state_id) == saved_game


async def test_summary_api_leaves_unanswered_lessons_ungraded(
    sqlite_storage, summary_client
):
    game = await generate_test_state(use_mock=True)
    state_id = await sqlite_storage.store_state(game)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    summary = response.json()
    assert [card["summary"] for card in summary["chapterSummaries"]] == game[
        "chapter_summaries"
    ]
    assert summary["educationalQuestions"] == []
    assert (
        summary["statistics"]["questionsAnswered"]
        == summary["statistics"]["correctAnswers"]
        == 0
    )


@pytest.mark.parametrize(
    "questions", [None, 123, [], [{"question": "Unanswered?", "is_correct": True}]]
)
async def test_missing_answers_preserve_recaps_without_creating_a_grade(
    sqlite_storage,
    summary_client,
    saved_game,
    questions,
):
    saved_game["lesson_questions"] = []
    for chapter in saved_game["chapters"]:
        if chapter["chapter_type"] == "lesson":
            chapter["question"] = chapter["response"] = None
    saved_game["metadata"]["simulation_metadata"] = {"lesson_questions": questions}
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data["chapterSummaries"]) == 10
    assert [c["summary"] for c in data["chapterSummaries"][:9]] == saved_game[
        "chapter_summaries"
    ]
    assert data["educationalQuestions"] == []
    assert (
        data["statistics"]["questionsAnswered"]
        == data["statistics"]["correctAnswers"]
        == 0
    )


async def test_summary_format_failure_is_an_http_error(
    sqlite_storage,
    summary_client,
    saved_game,
    monkeypatch,
):
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    monkeypatch.setattr(
        "app.services.summary.chapter_processor.ChapterProcessor.extract_chapter_summaries",
        MagicMock(side_effect=RuntimeError("recaps unavailable")),
    )
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 500
    assert "statistics" not in response.json()


async def test_summary_keeps_valid_recaps_around_a_damaged_slot(
    sqlite_storage,
    summary_client,
    saved_game,
):
    saved_game["chapter_summaries"][1] = None
    saved_game["summary_chapter_titles"][2] = None
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    cards = response.json()["chapterSummaries"]
    assert len(cards) == 10
    assert cards[0]["summary"] == saved_game["chapter_summaries"][0]
    assert cards[1]["title"] == saved_game["summary_chapter_titles"][1]
    assert cards[1]["summary"].startswith(saved_game["chapters"][1]["content"][:50])
    assert cards[2]["summary"] == saved_game["chapter_summaries"][2]
    assert cards[2]["title"]
    assert await sqlite_storage.get_state(state_id) == saved_game


@pytest.mark.parametrize("omit_questions", [False, True])
async def test_imported_conclusion_can_be_viewed_without_a_summary_chapter(
    sqlite_storage, omit_questions
):
    game = _build_completed_state().model_dump(mode="json")
    if omit_questions:
        del game["lesson_questions"]
    with TestClient(_make_summary_app(sqlite_storage, uuid4())) as client:
        imported = client.post("/adventure/api/store-adventure-state", json=game)
        assert imported.status_code == 200
        state_id = imported.json()["state_id"]
        response = client.get(
            "/adventure/api/adventure-summary", params={"state_id": state_id}
        )
    assert (await sqlite_storage.get_state(state_id))["lesson_questions"] == []
    assert response.status_code == 200
    assert response.json()["educationalQuestions"] == []
    assert response.json()["statistics"]["questionsAnswered"] == 0
    assert response.json()["statistics"]["correctAnswers"] == 0


async def test_malformed_chapter_response_does_not_hide_saved_answers(
    sqlite_storage,
    summary_client,
    saved_game,
):
    saved_game["chapters"][1]["response"]["chosen_answer"] = None
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    assert response.json()["statistics"]["correctAnswers"] == 2
    assert response.json()["statistics"]["questionsAnswered"] == 3


def test_completed_import_tolerates_null_review_lists(sqlite_storage, saved_game):
    saved_game.update(lesson_questions=None, summary_chapter_titles=None)
    with TestClient(_make_summary_app(sqlite_storage, uuid4())) as client:
        imported = client.post("/adventure/api/store-adventure-state", json=saved_game)
        assert imported.status_code == 200
        response = client.get(
            "/adventure/api/adventure-summary", params=imported.json()
        )
    assert response.status_code == 200
    assert response.json()["statistics"]["questionsAnswered"] == 3
    assert response.json()["statistics"]["correctAnswers"] == 2


async def test_answer_key_can_survive_only_in_the_chapter(
    sqlite_storage, summary_client, saved_game
):
    lesson = saved_game["chapters"][3]
    lesson["response"] = None
    row = saved_game["lesson_questions"][1]
    for field in ("answers", "is_correct", "correct_answer"):
        row.pop(field)
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    answers = response.json()["educationalQuestions"]
    assert len(answers) == 3
    assert answers[1]["userAnswer"] == row["chosen_answer"]
    assert answers[1]["isCorrect"] is False
    assert answers[1]["correctAnswer"] == "It reflects sunlight"


async def test_simulation_export_with_top_level_answers_preserves_its_grade(
    sqlite_storage,
    summary_client,
    saved_game,
):
    for chapter in saved_game["chapters"]:
        if chapter["chapter_type"] == "lesson":
            chapter["response"] = None
    saved_game["simulation_metadata"] = {
        "lesson_questions": saved_game.pop("lesson_questions")
    }
    state_id = await sqlite_storage.store_state(saved_game, explicit_is_complete=True)
    response = summary_client.get(
        "/adventure/api/adventure-summary", params={"state_id": state_id}
    )
    assert response.status_code == 200
    assert response.json()["statistics"]["correctAnswers"] == 2
    assert response.json()["statistics"]["questionsAnswered"] == 3
