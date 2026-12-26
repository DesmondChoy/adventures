"""Regression tests for reconstructing serialized adventure state."""

from copy import deepcopy

from app.models.story import ChapterType
from app.services.adventure_state_manager import AdventureStateManager
from tests.utils.generate_test_state import generate_test_state


async def test_reconstruction_normalizes_uppercase_chapter_types() -> None:
    stored_state = deepcopy(await generate_test_state(use_mock=True))
    stored_state["planned_chapter_types"] = [
        chapter_type.upper() for chapter_type in stored_state["planned_chapter_types"]
    ]
    for chapter in stored_state["chapters"]:
        chapter["chapter_type"] = chapter["chapter_type"].upper()

    state = await AdventureStateManager().reconstruct_state_from_storage(stored_state)

    assert state is not None
    assert all(
        isinstance(chapter.chapter_type, ChapterType) for chapter in state.chapters
    )
    assert all(
        isinstance(chapter_type, ChapterType)
        for chapter_type in state.planned_chapter_types
    )
    assert state.chapters[-1].chapter_type == ChapterType.CONCLUSION


async def test_reconstruction_supplies_required_defaults() -> None:
    stored_state = deepcopy(await generate_test_state(use_mock=True))
    stored_state.pop("selected_narrative_elements")
    stored_state.pop("selected_sensory_details")
    stored_state.pop("planned_chapter_types")

    state = await AdventureStateManager().reconstruct_state_from_storage(stored_state)

    assert state is not None
    assert state.selected_narrative_elements["settings"] == "Default Setting"
    assert state.selected_sensory_details["visuals"] == "Default Visual"
    assert len(state.planned_chapter_types) == state.story_length


async def test_missing_plan_preserves_conclusion_and_optional_summary() -> None:
    stored = await generate_test_state(use_mock=True)
    stored.pop("planned_chapter_types")
    stored["chapters"].append({
        "chapter_number": 11,
        "chapter_type": "SUMMARY",
        "content": "Memory Lane",
        "chapter_content": {"content": "Memory Lane"},
    })
    original = deepcopy(stored)
    state = await AdventureStateManager().reconstruct_state_from_storage(stored)
    assert state is not None
    assert [ch.chapter_type for ch in state.chapters[-2:]] == [
        ChapterType.CONCLUSION, ChapterType.SUMMARY
    ]
    assert state.planned_chapter_types == [ch.chapter_type for ch in state.chapters[:10]]
    assert stored == original


async def test_null_padded_plan_uses_legacy_question_and_preserves_history() -> None:
    stored = await generate_test_state(use_mock=True)
    stored["chapters"] = stored["chapters"][:2]
    del stored["chapters"][1]["chapter_type"]
    stored["planned_chapter_types"] = ["STORY", "LESSON"] + [None] * 8
    original = deepcopy(stored)
    state = await AdventureStateManager().reconstruct_state_from_storage(stored)
    assert state is not None
    assert state.chapters[1].chapter_type == ChapterType.LESSON
    assert state.chapters[1].question == original["chapters"][1]["question"]
    assert state.planned_chapter_types[2] != ChapterType.LESSON
    assert stored == original


async def test_legacy_numeric_strings_preserve_chapter_order_and_length() -> None:
    stored = await generate_test_state(use_mock=True)
    stored["story_length"] = "10"
    stored["chapters"][0]["chapter_number"] = "1"
    state = await AdventureStateManager().reconstruct_state_from_storage(stored)
    assert state is not None
    assert state.story_length == 10
    assert state.chapters[0].chapter_number == 1

    stored["chapters"][0]["chapter_number"] = "2"
    assert await AdventureStateManager().reconstruct_state_from_storage(stored) is None
