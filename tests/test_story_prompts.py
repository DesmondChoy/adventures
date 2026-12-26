"""Check the prompts used for chapter generation and visual extraction."""

import json
import random
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from app.models.story import AdventureState
from app.services.llm.prompt_engineering import build_prompt
from app.services.llm.prompt_templates import CHARACTER_VISUAL_UPDATE_PROMPT
from app.services.websocket import choice_processor
from app.services.websocket.content_generator import collect_previous_lessons


@pytest.mark.parametrize("chapter_number", [5, 8], ids=["reflect", "story"])
async def test_next_prompt_carries_only_the_selected_choice(
    monkeypatch, chapter_number
):
    saved = (Path(__file__).parent / "memory_lane" / "chapter_10.json").read_bytes()
    monkeypatch.setattr(choice_processor, "get_telemetry_service", lambda: AsyncMock())
    generate = AsyncMock(return_value=(None, None, False, False))
    monkeypatch.setattr(choice_processor, "_generate_and_append_chapter", generate)

    prompts = {}
    for index in range(3):
        state = AdventureState.model_validate_json(saved)
        state.chapters = state.chapters[:chapter_number]
        chapter = state.chapters[-1]
        chapter.response = None
        choice = chapter.chapter_content.choices[index]
        lessons = collect_previous_lessons(state)
        await choice_processor.process_non_start_choice(
            choice.next_chapter,
            choice.text,
            state,
            Mock(),
            "sky",
            "astronomy",
            Mock(),
            chapter_number=chapter_number,
        )
        assert chapter.response.choice_text == choice.text
        assert collect_previous_lessons(state) == lessons
        original = random.getstate()
        try:
            random.seed(42)
            prompts[choice.text] = build_prompt(state, previous_lessons=lessons)
        finally:
            random.setstate(original)

    assert generate.await_count == 3
    assert len(set(prompts.values())) == 3
    for selected, (_, prompt) in prompts.items():
        for option in prompts:
            assert prompt.count(option) == int(option == selected)
        assert prompt.count("**Outcome**") == len(lessons)


async def test_character_visual_example_round_trips_through_extractor():
    prompt = CHARACTER_VISUAL_UPDATE_PROMPT.replace(
        "{chapter_content}", "A fox stepped out."
    ).replace("{existing_visuals}", "{}")
    example = prompt.split("```json", 1)[1].split("```", 1)[0]
    visuals = await choice_processor.extract_character_visuals_from_response(
        f"```json{example}```", chapter_number=1
    )
    assert visuals == json.loads(example)
    assert visuals and all(isinstance(value, str) for value in visuals.values())
