"""Behavioral tests for chapter image latency optimizations."""

from __future__ import annotations

import asyncio
import base64
from io import BytesIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image

from app.models.story import (
    AdventureState,
    ChapterContent,
    ChapterData,
    ChapterType,
    StoryChoice,
)
from app.services.character_sheet import (
    await_character_sheet,
    start_character_sheet_task,
)
from app.services.llm.chapter_output import (
    GeneratedChapter,
    IllustratedNarrativeChapterResponse,
    IllustratedStoryChapterResponse,
    StoryChapterResponse,
)
from app.services.llm.providers import OpenAIService
from app.services.websocket import (
    content_generator,
    core as websocket_core,
    image_generator,
    stream_handler,
)


def _tiny_jpeg_b64() -> str:
    buf = BytesIO()
    Image.new("RGB", (4, 4), "green").save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _story_choices() -> list[StoryChoice]:
    return [
        StoryChoice(text=f"Path {i}", next_chapter=f"path_{i}")
        for i in range(1, 4)
    ]


def _make_state(chapters: list[ChapterData], next_type: ChapterType = ChapterType.STORY) -> AdventureState:
    planned = [ChapterType.STORY, next_type, ChapterType.CONCLUSION]
    return AdventureState(
        current_chapter_id="chapter_current",
        chapters=chapters,
        story_length=3,
        planned_chapter_types=planned,
        selected_narrative_elements={"settings": "Clockwork Observatory"},
        selected_sensory_details={
            "visuals": "Brass gears",
            "sounds": "Soft ticking",
            "smells": "Warm oil",
        },
        selected_theme="Curiosity",
        selected_moral_teaching="Share knowledge",
        selected_plot_twist="A hidden map appears",
        protagonist_name="Kai",
        protagonist_description="A curious kid with brass goggles",
        metadata={
            "story_category": "clockwork_sky_city",
            "lesson_topic": "Astronomy",
            "agency": {
                "name": "Clockwork Owl",
                "category": "companions",
                "visual_details": "brass feathers",
            },
        },
    )


class _RecordingWebSocket:
    def __init__(self) -> None:
        self.frames: list[tuple[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.frames.append(("json", payload))

    async def send_text(self, text: str) -> None:
        self.frames.append(("text", text))


def test_illustrated_response_strips_scene_header() -> None:
    parsed = IllustratedStoryChapterResponse(
        content="Kai stepped onto the brass catwalk.",
        choices=["Climb up", "Look down", "Call the owl"],
        image_scene="# SCENE_DESCRIPTION\nKai balances on the golden gears with his owl.",
    )
    assert parsed.image_scene == "Kai balances on the golden gears with his owl."


@pytest.mark.asyncio
async def test_openai_structured_chapter_uses_illustrated_schema_for_ch2_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_formats: list[type] = []

    async def fake_parse(**kwargs: Any) -> Any:
        fmt = kwargs["text_format"]
        observed_formats.append(fmt)
        if fmt is StoryChapterResponse:
            parsed = fmt(
                content="Chapter one begins.",
                choices=["Owl", "Fox", "Compass"],
            )
        else:
            parsed = fmt(
                content="Chapter two unfolds.",
                choices=["Left", "Right", "Up"],
                image_scene="Kai leaps across brass cogs beside the Clockwork Owl.",
            )
        return SimpleNamespace(
            status="completed",
            output_parsed=parsed,
            output=[],
            id="resp-1",
            _request_id="req-1",
            usage=None,
        )

    service = OpenAIService.__new__(OpenAIService)
    service.model = "gpt-5.6-luna"
    service.client = MagicMock()
    service.client.with_options.return_value.responses.parse = fake_parse
    monkeypatch.setattr(
        "app.services.llm.providers.build_prompt",
        lambda **_kwargs: ("sys", "usr"),
    )

    ch1_state = _make_state([])
    ch1_res = await service.generate_structured_chapter({}, ch1_state)
    assert ch1_res.image_scene is None

    ch1 = ChapterData(
        chapter_number=1,
        content="Chapter one begins.",
        chapter_type=ChapterType.STORY,
        chapter_content=ChapterContent(content="Chapter one begins.", choices=_story_choices()),
    )
    ch2_state = _make_state([ch1], ChapterType.STORY)
    ch2_res = await service.generate_structured_chapter({}, ch2_state)
    assert ch2_res.image_scene == "Kai leaps across brass cogs beside the Clockwork Owl."
    assert observed_formats == [StoryChapterResponse, IllustratedStoryChapterResponse]


@pytest.mark.asyncio
async def test_generate_chapter_image_skips_scene_llm_when_inline_scene_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ch1 = ChapterData(
        chapter_number=1,
        content="Opening.",
        chapter_type=ChapterType.STORY,
        chapter_content=ChapterContent(content="Opening.", choices=_story_choices()),
    )
    state = _make_state([ch1], ChapterType.STORY)
    state.metadata["character_sheet"] = {
        "jpeg_b64": _tiny_jpeg_b64(),
        "mime": "image/jpeg",
        "locked_chapter": 1,
        "agency_name": "Clockwork Owl",
        "visual_summary": "Kai + Clockwork Owl",
    }

    scene_llm = AsyncMock(side_effect=AssertionError("generate_image_scene should not run"))
    captured: dict[str, Any] = {}

    async def fake_generate_image_async(prompt: str, **kwargs: Any) -> str:
        captured["prompt"] = prompt
        captured["reference_image"] = kwargs.get("reference_image")
        return "img-b64"

    monkeypatch.setattr(image_generator.chapter_manager, "generate_image_scene", scene_llm)
    monkeypatch.setattr(
        image_generator,
        "get_image_service",
        lambda: SimpleNamespace(generate_image_async=fake_generate_image_async),
    )

    chapter_content = ChapterContent(
        content="Chapter two text.",
        choices=_story_choices(),
        image_scene="Kai grips the glowing gear wheel while the owl spreads its wings.",
    )
    tasks = await image_generator.start_image_generation_tasks(
        current_chapter_number=2,
        chapter_type=ChapterType.STORY,
        chapter_content=chapter_content,
        state=state,
    )
    results = await asyncio.gather(*(task for _, task in tasks))

    assert results == ["img-b64"]
    scene_llm.assert_not_awaited()
    assert "Kai grips the glowing gear wheel" in captured["prompt"]
    assert captured["reference_image"] is not None


@pytest.mark.asyncio
async def test_background_character_sheet_task_overlaps_and_is_reused() -> None:
    gate = asyncio.Event()
    jpeg_b64 = _tiny_jpeg_b64()
    calls = 0

    async def slow_sheet(*_args: Any, **_kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        await gate.wait()
        return jpeg_b64

    state = _make_state([])
    image_service = SimpleNamespace(generate_image_async=slow_sheet)

    task = start_character_sheet_task(state, image_service=image_service)
    assert task is not None
    # Second call reuses the in-flight task rather than launching a duplicate.
    assert start_character_sheet_task(state, image_service=image_service) is task

    # Simulate story generation completing concurrently before awaiting sheet.
    gate.set()
    sheet = await await_character_sheet(state, image_service=image_service)

    assert sheet is not None
    assert calls == 1
    assert "character_sheet" in state.metadata


@pytest.mark.asyncio
async def test_ch2_chapter_image_delivers_during_streaming_before_choices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ch1 = ChapterData(
        chapter_number=1,
        content="Chapter one.",
        chapter_type=ChapterType.STORY,
        chapter_content=ChapterContent(content="Chapter one.", choices=_story_choices()),
    )
    state = _make_state([ch1], ChapterType.STORY)
    websocket = _RecordingWebSocket()

    class FastLLM:
        async def generate_structured_chapter(self, **_kwargs: Any) -> GeneratedChapter:
            return GeneratedChapter(
                content="Word1 word2 word3 word4 word5 word6 word7 word8 word9 word10.",
                choices=("A", "B", "C"),
                image_scene="Kai climbs the golden brass tower.",
            )

    async def fast_image_task() -> str:
        await asyncio.sleep(0.01)
        return "fast-chapter-img"

    async def fake_start_images(*_args: Any, **_kwargs: Any) -> list[tuple[str, asyncio.Task]]:
        return [("chapter", asyncio.create_task(fast_image_task()))]

    monkeypatch.setattr(content_generator, "get_llm_service", lambda: FastLLM())
    monkeypatch.setattr(image_generator, "start_image_generation_tasks", fake_start_images)
    monkeypatch.setattr(stream_handler, "WORD_DELAY", 0.01)
    monkeypatch.setattr(stream_handler, "PARAGRAPH_DELAY", 0.01)

    await stream_handler.stream_chapter_with_live_generation(
        story_category="clockwork_sky_city",
        lesson_topic="Astronomy",
        state=state,
        websocket=websocket,
        state_manager=None,
    )

    img_idx = next(
        idx
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "chapter_image_update"
    )
    choices_idx = next(
        idx
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "choices"
    )
    replace_idx = next(
        idx
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "replace_content"
    )
    assert img_idx < replace_idx < choices_idx


@pytest.mark.asyncio
async def test_ch1_choice_images_deliver_after_choices_in_completion_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _make_state([], ChapterType.STORY)
    websocket = _RecordingWebSocket()

    class Ch1LLM:
        async def generate_structured_chapter(self, **_kwargs: Any) -> GeneratedChapter:
            return GeneratedChapter(
                content="Welcome to Clockwork Sky City.",
                choices=("Owl", "Fox", "Compass"),
            )

    async def delayed(val: str, delay: float) -> str:
        await asyncio.sleep(delay)
        return val

    async def fake_start_images(*_args: Any, **_kwargs: Any) -> list[tuple[int, asyncio.Task]]:
        return [
            (0, asyncio.create_task(delayed("img-0", 0.06))),
            (1, asyncio.create_task(delayed("img-1", 0.01))),
            (2, asyncio.create_task(delayed("img-2", 0.03))),
        ]

    monkeypatch.setattr(content_generator, "get_llm_service", lambda: Ch1LLM())
    monkeypatch.setattr(image_generator, "start_image_generation_tasks", fake_start_images)
    monkeypatch.setattr(stream_handler, "WORD_DELAY", 0)
    monkeypatch.setattr(stream_handler, "PARAGRAPH_DELAY", 0)

    await stream_handler.stream_chapter_with_live_generation(
        story_category="clockwork_sky_city",
        lesson_topic="Astronomy",
        state=state,
        websocket=websocket,
        state_manager=None,
    )

    choices_idx = next(
        idx
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "choices"
    )
    choice_img_events = [
        (idx, payload["choice_index"])
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "choice_image_update"
    ]
    assert all(idx > choices_idx for idx, _ in choice_img_events)
    assert [choice_idx for _, choice_idx in choice_img_events] == [1, 2, 0]


@pytest.mark.asyncio
async def test_conclusion_image_prestarts_during_streaming_and_reuses_in_send_story_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ch1 = ChapterData(
        chapter_number=1,
        content="One.",
        chapter_type=ChapterType.STORY,
        chapter_content=ChapterContent(content="One.", choices=_story_choices()),
    )
    ch2 = ChapterData(
        chapter_number=2,
        content="Two.",
        chapter_type=ChapterType.STORY,
        chapter_content=ChapterContent(content="Two.", choices=_story_choices()),
    )
    state = _make_state([ch1, ch2], ChapterType.STORY)
    websocket = _RecordingWebSocket()
    start_calls = 0

    class ConclusionLLM:
        async def generate_structured_chapter(self, **_kwargs: Any) -> GeneratedChapter:
            return GeneratedChapter(
                content="The city glides safely into sunset.",
                choices=(),
                image_scene="Kai waves from the golden skyship deck at sunset.",
            )

    async def conclusion_image() -> str:
        return "conclusion-img-b64"

    async def fake_start_images(*_args: Any, **_kwargs: Any) -> list[tuple[str, asyncio.Task]]:
        nonlocal start_calls
        start_calls += 1
        return [("chapter", asyncio.create_task(conclusion_image()))]

    monkeypatch.setattr(content_generator, "get_llm_service", lambda: ConclusionLLM())
    monkeypatch.setattr(image_generator, "start_image_generation_tasks", fake_start_images)
    monkeypatch.setattr(stream_handler, "_record_chapter_viewed", AsyncMock())
    monkeypatch.setattr(stream_handler, "WORD_DELAY", 0)
    monkeypatch.setattr(stream_handler, "PARAGRAPH_DELAY", 0)

    _, _, chapter_content = await stream_handler.stream_chapter_with_live_generation(
        story_category="clockwork_sky_city",
        lesson_topic="Astronomy",
        state=state,
        websocket=websocket,
        state_manager=None,
    )
    state.chapters.append(
        ChapterData(
            chapter_number=3,
            content=chapter_content.content,
            chapter_type=ChapterType.CONCLUSION,
            chapter_content=chapter_content,
        )
    )

    await websocket_core.send_story_complete(
        websocket=websocket,
        state=state,
        connection_data={"adventure_id": None, "user_id": None},
        already_streamed=True,
    )

    assert start_calls == 1
    story_complete_idx = next(
        idx
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "story_complete"
    )
    img_idx = next(
        idx
        for idx, (kind, payload) in enumerate(websocket.frames)
        if kind == "json" and payload.get("type") == "chapter_image_update"
    )
    assert img_idx > story_complete_idx


@pytest.mark.asyncio
async def test_prose_streams_while_chapter_image_waits_for_portrait(monkeypatch):
    opening = ChapterData(
        chapter_number=1,
        content="Opening.",
        chapter_type=ChapterType.STORY,
        chapter_content=ChapterContent(content="Opening.", choices=_story_choices()),
    )
    state = _make_state([opening])
    websocket = _RecordingWebSocket()
    release = asyncio.Event()
    waiting = asyncio.Event()
    portrait = _tiny_jpeg_b64()

    async def generate_portrait(*args, **kwargs):
        await release.wait()
        return portrait

    async def join_portrait(*args, **kwargs):
        waiting.set()
        return await await_character_sheet(*args, **kwargs)

    model = AsyncMock()
    model.generate_structured_chapter.return_value = GeneratedChapter(
        content="Kai climbs the tower.",
        choices=("A", "B", "C"),
        image_scene="Kai on the brass tower.",
    )
    images = AsyncMock()
    images.generate_image_async.return_value = "illustration"
    monkeypatch.setattr(content_generator, "get_llm_service", lambda: model)
    monkeypatch.setattr(image_generator, "get_image_service", lambda: images)
    monkeypatch.setattr(image_generator, "await_character_sheet", join_portrait)
    monkeypatch.setattr(stream_handler, "WORD_DELAY", 0)
    monkeypatch.setattr(stream_handler, "PARAGRAPH_DELAY", 0)
    start_character_sheet_task(
        state, image_service=SimpleNamespace(generate_image_async=generate_portrait)
    )
    stream = asyncio.create_task(
        stream_handler.stream_chapter_with_live_generation(
            "clockwork_sky_city", "Astronomy", state, websocket, None
        )
    )
    try:
        await asyncio.wait_for(waiting.wait(), timeout=2)
        assert websocket.frames[0][1]["type"] == "chapter_update"
        assert ("text", "Kai ") in websocket.frames
        images.generate_image_async.assert_not_called()
    finally:
        release.set()
        await stream

    images.generate_image_async.assert_awaited_once()
    reference = images.generate_image_async.await_args.kwargs["reference_image"]
    assert reference.jpeg_bytes == base64.b64decode(portrait)
    assert ("json", {
        "type": "chapter_image_update", "chapter_number": 2, "image_data": "illustration"
    }) in websocket.frames


def test_agency_lookup_prefers_full_names_and_supports_aliases():
    lookup = image_generator.build_agency_lookup()
    match = image_generator.find_matching_agency_option
    assert match("Become a wise Scholar", lookup).startswith("Scholar [")
    assert match("Bring a wise companion", lookup).startswith("Wise Owl [")
    assert match("Carry a teapot", lookup) is None


@pytest.mark.asyncio
async def test_missing_portrait_uses_scene_and_synthesis_with_chapter_context(monkeypatch):
    state = _make_state([], ChapterType.REFLECT)
    state.metadata["adventure_id"] = "test-id"
    scene = AsyncMock(return_value="Brass tower")
    images = AsyncMock()
    images.generate_image_async.side_effect = [None, "illustration"]
    images.synthesize_image_prompt.return_value = "Illustrate the tower"
    monkeypatch.setattr(image_generator.chapter_manager, "generate_image_scene", scene)
    monkeypatch.setattr(image_generator, "get_image_service", lambda: images)
    tasks = await image_generator.start_image_generation_tasks(
        2, ChapterType.REFLECT, ChapterContent(content="Tower.", choices=_story_choices()), state
    )
    assert await tasks[0][1] == "illustration"
    context = {"adventure_id": "test-id", "chapter_number": 2, "chapter_type": "reflect"}
    scene.assert_awaited_once_with("Tower.", state.character_visuals, context=context)
    assert images.synthesize_image_prompt.await_args.args[0] == "Brass tower"
    images.generate_image_async.assert_awaited_with(
        "Illustrate the tower", context=context, reference_image=None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", ["timeout", "cancel", "disconnect"])
async def test_interrupted_chapter_image_releases_pending_portrait(monkeypatch, interrupt):
    state = _make_state([])
    waiting = asyncio.Event()
    release = asyncio.Event()
    images = AsyncMock()

    async def blocked(*args, **kwargs):
        await release.wait()

    images.generate_image_async.side_effect = blocked
    monkeypatch.setattr(image_generator, "get_image_service", lambda: images)
    monkeypatch.setattr(image_generator.chapter_manager, "generate_image_scene", blocked)
    portrait = start_character_sheet_task(state, image_service=images)
    content = ChapterContent(
        content="Tower.",
        choices=_story_choices(),
        image_scene="Climbing the tower." if interrupt == "timeout" else None,
    )
    tasks = await image_generator.start_image_generation_tasks(2, ChapterType.STORY, content, state)
    try:
        if interrupt == "disconnect":
            image_generator.cancel_pending_image_tasks(tasks)
        else:
            async def wait_for_image(pending, *, timeout, return_when):
                assert 0 < timeout <= 30
                waiting.set()
                if interrupt == "cancel":
                    await release.wait()
                return set(), set(pending)

            monkeypatch.setattr(asyncio, "wait", wait_for_image)
            delivery = asyncio.create_task(
                image_generator.process_image_tasks(tasks, 2, _RecordingWebSocket())
            )
            await asyncio.wait_for(waiting.wait(), timeout=2)
            if interrupt == "cancel":
                delivery.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await delivery
            else:
                await delivery
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(tasks[0][1]), timeout=2)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(portrait), timeout=2)
        assert state._character_sheet_task is None
    finally:
        release.set()
        await asyncio.gather(portrait, tasks[0][1], return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [False, True])
async def test_scene_error_reuses_portrait_for_preview(monkeypatch, cached):
    state = _make_state([])
    images = AsyncMock()
    images.generate_image_async.return_value = "illustration"

    async def delayed_portrait(*args, **kwargs):
        await asyncio.sleep(0)
        return _tiny_jpeg_b64()

    if cached:
        state.metadata["character_sheet"] = {"jpeg_b64": _tiny_jpeg_b64()}
    else:
        start_character_sheet_task(
            state, image_service=SimpleNamespace(generate_image_async=delayed_portrait)
        )
    monkeypatch.setattr(image_generator, "get_image_service", lambda: images)
    monkeypatch.setattr(
        image_generator.chapter_manager, "generate_image_scene", AsyncMock(side_effect=ValueError)
    )
    tasks = await image_generator.start_image_generation_tasks(
        2, ChapterType.STORY, ChapterContent(content="Tower.", choices=_story_choices()), state
    )
    lock = asyncio.Lock()
    sends = []

    async def send_json(payload):
        sends.append((lock.locked(), payload["image_data"]))

    await image_generator.process_image_tasks(
        tasks, 2, SimpleNamespace(send_json=send_json), send_lock=lock
    )
    assert sends == [(True, "illustration")]
    images.synthesize_image_prompt.assert_not_called()
    assert "Tower." in images.generate_image_async.await_args.args[0]
    assert images.generate_image_async.await_args.kwargs["reference_image"] is not None


@pytest.mark.asyncio
async def test_agency_images_use_choice_text_if_lookup_fails(monkeypatch):
    images = AsyncMock()
    monkeypatch.setattr(image_generator, "get_image_service", lambda: images)
    monkeypatch.setattr("app.services.llm.prompt_templates.categories", None)
    content = ChapterContent(content="Opening.", choices=_story_choices())
    state = _make_state([])
    start = image_generator.start_image_generation_tasks
    assert await start(0, ChapterType.STORY, content, state) == []
    tasks = await start(1, ChapterType.STORY, content, state)
    await asyncio.gather(*(task for _, task in tasks))
    assert [i for i, _ in tasks] == [0, 1, 2]
    for call in images.generate_image_async.await_args_list:
        index = call.kwargs["context"]["choice_index"]
        assert content.choices[index].text in call.args[0]
