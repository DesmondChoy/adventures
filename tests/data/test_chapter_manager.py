import pytest

from app.models.story import ChapterType
from app.services.chapter_manager import ChapterManager


def test_initialize_adventure_plans_ten_chapters() -> None:
    state = ChapterManager.initialize_adventure_state(
        10, "Astronomy", "clockwork_sky_city"
    )

    assert state.metadata["story_category"] == "clockwork_sky_city"
    plan = state.planned_chapter_types
    assert len(plan) == state.story_length == 10
    assert plan[-1] == ChapterType.CONCLUSION
    assert plan.count(ChapterType.LESSON) == 3
    assert plan.count(ChapterType.REFLECT) == 1
    assert ChapterManager.check_chapter_sequence(plan)


def test_initialize_adventure_rejects_missing_topic() -> None:
    with pytest.raises(ValueError, match="Need at least 3 questions, but only have 0"):
        ChapterManager.initialize_adventure_state(
            10, "Nonexistent topic", "clockwork_sky_city"
        )
