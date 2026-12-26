"""Exercise recap recovery through the real provider, manager and WebSocket writers."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.models.story import AdventureState
from app.services.llm import providers
from app.services.llm.factory import LLMServiceFactory
from app.services.websocket import choice_processor
from app.services.websocket.summary_generator import ensure_all_summaries_exist
from tests.helpers.sqlite_state_storage import SQLiteAdventureStorage


@pytest.fixture
def state() -> AdventureState:
    path = Path(__file__).parent / "memory_lane" / "chapter_10.json"
    return AdventureState.model_validate_json(path.read_bytes())


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    models = MagicMock()
    models.generate_content.side_effect = RuntimeError("direct request failed")
    models.generate_content_stream.side_effect = RuntimeError("stream failed")
    monkeypatch.setattr(
        providers.genai, "Client", lambda **kwargs: SimpleNamespace(models=models)
    )
    return models


async def test_failed_direct_request_recovers_from_stream(state, models):
    models.generate_content_stream.side_effect = None
    models.generate_content_stream.return_value = [
        SimpleNamespace(text="# CHAPTER TITLE\nThe Ferry\n"),
        SimpleNamespace(text="# CHAPTER SUMMARY\nWe found a way home."),
    ]
    chapter = state.chapters[-1]

    await choice_processor.generate_conclusion_chapter_summary(
        chapter, state, AsyncMock(), persist_state=False
    )

    models.generate_content.assert_called_once()
    models.generate_content_stream.assert_called_once()
    assert (
        chapter.content in models.generate_content_stream.call_args.kwargs["contents"]
    )
    assert state.summary_chapter_titles[9] == "The Ferry"
    assert state.chapter_summaries[9] == "We found a way home."


async def test_successful_background_retry_can_update_recap(state, models):
    models.generate_content.side_effect = None
    models.generate_content.return_value = SimpleNamespace(
        text="# CHAPTER TITLE\nDark Docks\n# CHAPTER SUMMARY\nWe chose Clever Squirrel."
    )

    await choice_processor.generate_chapter_summary_background(state.chapters[0], state)

    models.generate_content_stream.assert_not_called()
    assert state.summary_chapter_titles[0] == "Dark Docks"
    assert state.chapter_summaries[0] == "We chose Clever Squirrel."


@pytest.mark.parametrize(
    "failure", ["sdk", "factory", "empty", "title_only", "summary_only", "short"]
)
async def test_failed_background_retry_preserves_saved_recap(
    state, models, monkeypatch, failure
):
    if failure == "factory":
        monkeypatch.setattr(
            LLMServiceFactory,
            "create_for_use_case",
            MagicMock(side_effect=RuntimeError("factory failed")),
        )
    elif failure != "sdk":
        models.generate_content.side_effect = None
        models.generate_content.return_value = SimpleNamespace(
            text={
                "empty": "",
                "title_only": "# CHAPTER TITLE\nMissing recap",
                "summary_only": "# CHAPTER SUMMARY\nMissing title",
                "short": "# CHAPTER TITLE\nA title\n# CHAPTER SUMMARY\n...",
            }[failure]
        )
    original = state.chapter_summaries[0], state.summary_chapter_titles[0]

    await choice_processor.generate_chapter_summary_background(state.chapters[0], state)

    assert (state.chapter_summaries[0], state.summary_chapter_titles[0]) == original
    if failure == "sdk":
        models.generate_content_stream.assert_called_once()
    elif failure == "empty":
        models.generate_content_stream.assert_not_called()


async def test_failed_conclusion_retry_persists_original_recap(
    state, models, monkeypatch
):
    state.chapter_summaries.append("We guided the ferry home.")
    state.summary_chapter_titles.append("The Last Ferry")
    owner = uuid4()
    with closing(SQLiteAdventureStorage()) as storage:
        monkeypatch.setattr(
            choice_processor, "get_state_storage_service", lambda: storage
        )
        original = state.model_dump(mode="json")
        adventure_id = await storage.store_state(original, user_id=owner)

        saved_id = await choice_processor.generate_conclusion_chapter_summary(
            state.chapters[-1],
            state,
            AsyncMock(),
            connection_data={"adventure_id": adventure_id, "user_id": owner},
        )

        assert saved_id == adventure_id
        record = await storage.get_adventure_record(adventure_id)
        assert record["is_complete"] is True
        assert record["state_data"] == original
        models.generate_content_stream.assert_called_once()


async def test_failed_backfill_keeps_saved_title_and_fills_missing_recap(state, models):
    state.chapter_summaries[0] = ""
    title = state.summary_chapter_titles[0]

    await ensure_all_summaries_exist(state)

    assert state.summary_chapter_titles[0] == title
    assert state.chapter_summaries[0].startswith(state.chapters[0].content[:30])


async def test_failed_backfill_preserves_recap_written_during_generation(state, models):
    original = state.chapter_summaries[0]
    state.chapter_summaries[0] = ""

    def finish_other_request(**kwargs):
        state.chapter_summaries[0] = original
        raise RuntimeError("late provider failure")

    models.generate_content.side_effect = finish_other_request
    await ensure_all_summaries_exist(state)

    assert state.chapter_summaries[0] == original


async def test_failed_visual_request_still_returns_empty_text(models):
    service = LLMServiceFactory.create_for_use_case("character_visual_processing")

    assert await service.generate_character_visuals_json("visuals") == ""
    models.generate_content_stream.assert_not_called()
