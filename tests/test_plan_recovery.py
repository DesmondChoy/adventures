"""Rebuild missing plans from recorded chapters without replaying player choices."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from app.models.story import ChapterContent, ChapterType
from app.services import chapter_manager
from app.services.adventure_state_manager import AdventureStateManager
from app.services.chapter_manager import ChapterManager
from app.services.websocket import choice_processor


def saved_prefix(length):
    saved = json.loads(
        (Path(__file__).parent / "memory_lane/chapter_10.json").read_text()
    )
    del saved["planned_chapter_types"]
    saved["chapters"] = saved["chapters"][:length]
    saved["chapter_summaries"] = saved["chapter_summaries"][:length]
    saved["summary_chapter_titles"] = saved["summary_chapter_titles"][:length]
    saved["lesson_questions"] = [
        ch["question"] for ch in saved["chapters"] if ch["question"]
    ]
    return saved


@pytest.mark.parametrize(
    "index,text", [(0, "A reflection appeared."), (4, "The sky cleared.")]
)
async def test_recorded_story_and_reflect_types_outweigh_prose(index, text):
    saved = saved_prefix(5)
    chapter = saved["chapters"][index]
    chapter["content"] = chapter["chapter_content"]["content"] = text
    original = deepcopy(saved)

    state = await AdventureStateManager().reconstruct_state_from_storage(saved)

    assert state is not None
    restored = state.model_dump(mode="json")
    assert restored["chapters"][index] == original["chapters"][index]
    assert restored["chapters"] == original["chapters"]
    assert restored["lesson_questions"] == original["lesson_questions"]
    assert state.total_lessons == 2 and state.correct_lesson_answers == 1
    assert state.current_chapter_number == 6
    assert state.planned_chapter_types[:5] == [c.chapter_type for c in state.chapters]
    assert ChapterManager.check_chapter_sequence(state.planned_chapter_types)
    assert saved == original


@pytest.mark.parametrize("partial", [[], ["STORY", "LESSON"]])
async def test_existing_lesson_cannot_be_followed_by_another(monkeypatch, partial):
    saved = saved_prefix(2)
    saved["planned_chapter_types"] = partial
    # Unconstrained generation would place a lesson at Chapter 3.
    rng = Mock()
    rng.randint.return_value = 2
    rng.choice.side_effect = lambda options: options[0]
    monkeypatch.setattr(chapter_manager, "random", rng)

    state = await AdventureStateManager().reconstruct_state_from_storage(saved)

    assert state is not None
    plan = state.planned_chapter_types
    assert len(plan) == state.story_length == 10
    assert plan[1] == ChapterType.LESSON
    assert plan[2] != ChapterType.LESSON
    assert ChapterManager.check_chapter_sequence(plan)


async def test_saved_start_recovers_a_playable_plan(monkeypatch):
    saved = ChapterManager.initialize_adventure_state(
        10, "Astronomy", "clockwork_sky_city"
    ).model_dump(mode="json")
    del saved["planned_chapter_types"]
    manager = AdventureStateManager()
    state = await manager.reconstruct_state_from_storage(saved)

    assert state is not None
    plan = state.planned_chapter_types
    assert len(plan) == state.story_length == 10
    assert ChapterManager.check_chapter_sequence(plan)
    assert plan.count(ChapterType.LESSON) == 3
    assert plan[-1] == ChapterType.CONCLUSION
    assert ChapterType.SUMMARY not in plan

    opening = ChapterContent.model_validate(
        saved_prefix(1)["chapters"][0]["chapter_content"]
    )
    monkeypatch.setattr(
        choice_processor, "generate_chapter", AsyncMock(return_value=(opening, None))
    )
    await choice_processor.process_start_choice(
        state, manager, "clockwork_sky_city", "Astronomy"
    )
    assert state.chapters[0].chapter_type == ChapterType.STORY
    assert state.chapters[0].chapter_content == opening
    assert state.current_chapter_number == 2


def test_short_partial_plan_cannot_introduce_an_early_conclusion():
    plan = ChapterManager.recover_chapter_plan(
        3, [ChapterType.STORY], [ChapterType.STORY, ChapterType.CONCLUSION]
    )
    assert plan == [ChapterType.STORY, ChapterType.STORY, ChapterType.CONCLUSION]


@pytest.mark.parametrize("position", range(1, 7))
def test_every_prefix_of_generated_plan_can_be_continued(monkeypatch, position):
    rng = Mock()
    rng.randint.return_value = position
    rng.choice.side_effect = lambda options: options[-1]
    monkeypatch.setattr(chapter_manager, "random", rng)
    plan = ChapterManager.determine_chapter_types(10, 3)
    for end in range(11):
        history = plan[:end]
        recovered = ChapterManager.recover_chapter_plan(10, history, [])
        assert recovered[:end] == history
        assert ChapterManager.check_chapter_sequence(recovered)
        assert recovered.count(ChapterType.LESSON) == 3
        assert recovered.count(ChapterType.REFLECT) == 1
        assert ChapterManager.recover_chapter_plan(10, history, plan) == plan


async def test_legacy_plan_with_two_lessons_survives_restore():
    saved = saved_prefix(5)
    plan = [c["chapter_type"] for c in saved_prefix(10)["chapters"]]
    plan[6] = "story"
    saved["planned_chapter_types"] = plan

    state = await AdventureStateManager().reconstruct_state_from_storage(saved)

    assert state is not None
    assert state.model_dump(mode="json")["planned_chapter_types"] == plan
    assert ChapterManager.check_chapter_sequence(state.planned_chapter_types)


async def test_incompatible_unfinished_history_is_not_rewritten():
    saved = saved_prefix(3)
    saved["chapters"][2] = deepcopy(saved["chapters"][1])
    saved["chapters"][2]["chapter_number"] = 3
    before = deepcopy(saved)

    manager = AdventureStateManager()
    assert await manager.reconstruct_state_from_storage(saved) is None
    assert manager.get_current_state() is None
    assert saved == before
