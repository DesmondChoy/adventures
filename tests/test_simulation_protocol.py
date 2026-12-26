"""Replay the WebSocket messages emitted by the adventure and summary handlers."""

import asyncio
import json
import logging
import runpy
import sys
from collections import deque
from unittest.mock import AsyncMock

import pytest

from app.models.story import AdventureState
from tests.simulations import adventure_test_runner as runner
from tests.simulations import run_test_analysis as analysis

STORY = "enchanted_forest_tales"
TOPIC = "Singapore History"
SUMMARY_READY = {"type": "summary_ready", "state_id": "saved-id"}
SUMMARY_COMPLETE = {
    "type": "summary_complete",
    "state": {
        "current_chapter_id": "end",
        "current_chapter": {
            "chapter_number": 11,
            "chapter_type": "summary",
            "content": "A recap of the adventure.",
        },
        "chapter_summaries": [str(i) for i in range(1, 11)],
    },
}


def story_messages():
    yield {"type": "adventure_status", "status": "new", "total_chapters": 10}
    yield {"type": "adventure_created", "adventure_id": "saved-id"}
    for number in range(1, 11):
        yield from chapter_messages(number)


def chapter_messages(number):
    chapter_type = {3: "lesson", 4: "reflect", 10: "conclusion"}.get(number, "story")
    question = None
    if chapter_type == "lesson":
        question = {
            "question": "What is one plus one?",
            "answers": [{"text": str(i), "is_correct": i == 2} for i in range(3)],
        }
    yield {
        "type": "chapter_update",
        "current_chapter": number,
        "total_chapters": 10,
        "state": {
            "current_chapter_id": f"chapter-{number}",
            "current_chapter": {
                "chapter_number": number,
                "chapter_type": chapter_type,
                "content": "",
                "question": question,
            },
        },
    }
    yield "Streamed prose"
    yield {"type": "replace_content", "content": f"Final text {number}"}
    if number < 10:
        yield {
            "type": "choices",
            "choices": [{"id": str(i), "text": str(i)} for i in range(3)],
        }
        return
    # send_story_complete updates progress again without a state payload.
    yield {"type": "chapter_update", "current_chapter": 10, "total_chapters": 10}
    yield {
        "type": "story_complete",
        "state": {"current_chapter_id": "end", "show_summary_button": True},
    }


class ScriptedSocket:
    def __init__(self, messages):
        self.pending = deque(messages)
        self.sent = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    async def close(self):
        self.closed = True

    async def recv(self):
        if not self.pending:
            raise asyncio.TimeoutError
        message = self.pending.popleft()
        return message if isinstance(message, str) else json.dumps(message)

    async def send(self, message):
        self.sent.append(json.loads(message))


@pytest.fixture
def generator(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    from tests.simulations import generate_all_chapters

    initial_state = AdventureState(
        current_chapter_id="start",
        selected_narrative_elements={"settings": "forest"},
        selected_sensory_details={
            "visuals": "trees",
            "sounds": "birds",
            "smells": "pine",
        },
        selected_theme="kindness",
        selected_moral_teaching="help others",
        selected_plot_twist="a secret",
    )
    monkeypatch.setattr(
        generate_all_chapters.ChapterManager,
        "initialize_adventure_state",
        lambda *args: initial_state,
    )
    return generate_all_chapters


@pytest.fixture
def test_runner(monkeypatch):
    cls = runner.AdventureTestRunner
    monkeypatch.setattr(cls, "setup_logging", lambda self: None)
    monkeypatch.setattr(cls, "logger", logging.getLogger("test_runner"), raising=False)
    monkeypatch.setattr(cls, "load_story_categories", lambda self: [STORY])
    monkeypatch.setattr(cls, "load_lesson_topics", lambda self: [TOPIC])
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    return cls()


async def test_runner_reveals_summary_with_story_complete_state(
    test_runner, monkeypatch
):
    ws = ScriptedSocket(
        [*story_messages(), {"type": "ping"}, SUMMARY_READY, SUMMARY_COMPLETE]
    )
    monkeypatch.setattr(runner.websockets, "connect", lambda *args, **kwargs: ws)
    result = await test_runner.run_single_adventure(STORY, TOPIC)

    reveal = next(m for m in ws.sent if m.get("choice") == "reveal_summary")
    assert reveal["state"]["current_chapter_id"] == "end"
    assert reveal["state"]["show_summary_button"]
    assert {"type": "pong"} in ws.sent
    assert result["summary_generated"] and not result["errors"]
    assert result["chapters_completed"] == 10
    assert result["choices_made"] == 9


@pytest.mark.parametrize(
    "summary",
    [
        [],
        [SUMMARY_READY],
        [SUMMARY_COMPLETE],
        [SUMMARY_READY, {"type": "summary_complete", "state": {}}],
        [
            {"type": "save_failed", "message": "save failed"},
            SUMMARY_READY,
            SUMMARY_COMPLETE,
        ],
        [
            {"type": "error", "message": "no conclusion"},
            SUMMARY_READY,
            SUMMARY_COMPLETE,
        ],
    ],
)
async def test_runner_rejects_missing_or_failed_summary(
    test_runner, monkeypatch, summary
):
    ws = ScriptedSocket([*story_messages(), *summary])
    monkeypatch.setattr(runner.websockets, "connect", lambda *args, **kwargs: ws)
    result = await test_runner.run_single_adventure(STORY, TOPIC)
    assert result["status"] == "failed"
    assert not result["summary_generated"]
    assert result["errors"] and result["errors"][0]
    if summary and "message" in summary[0]:
        assert summary[0]["message"] in result["errors"][0]


async def test_runner_reports_partial_suite_failure_and_exits_nonzero(
    test_runner, monkeypatch, caplog
):
    sockets = iter(
        [
            ScriptedSocket([*story_messages(), SUMMARY_READY, SUMMARY_COMPLETE]),
            ScriptedSocket([*story_messages(), SUMMARY_READY]),
        ]
    )
    monkeypatch.setattr(
        runner.websockets, "connect", lambda *args, **kwargs: next(sockets)
    )
    monkeypatch.setattr(sys, "argv", ["adventure_test_runner.py", "--runs", "2"])
    with caplog.at_level(logging.INFO, logger="test_runner"):
        exit_code = await runner.main()
    assert "Successful: 1" in caplog.text
    assert "Failed: 1" in caplog.text
    assert exit_code == 1


async def test_analysis_fails_without_a_log(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_test_analysis.py", "--analyze-only"])
    monkeypatch.setattr(analysis, "find_latest_log_file", lambda: None)
    with pytest.raises(SystemExit) as exit_code:
        await analysis.main()
    assert exit_code.value.code == 1


def test_generator_command_fails_on_server_error(generator, monkeypatch):
    ws = ScriptedSocket([{"type": "error", "message": "generation failed"}])
    monkeypatch.setattr(generator.websockets, "connect", AsyncMock(return_value=ws))
    monkeypatch.setattr(
        sys, "argv", [generator.__file__, "--category", STORY, "--topic", TOPIC]
    )
    with pytest.raises(SystemExit) as exit_code:
        runpy.run_path(generator.__file__, run_name="__main__")
    assert exit_code.value.code == 1
    assert ws.closed


async def test_conclusion_stops_on_story_complete_and_keeps_state(generator):
    ws = ScriptedSocket([*chapter_messages(10), {"type": "ping"}])
    content, choices, state = await generator.process_chapter(
        ws, 10, is_conclusion=True
    )

    assert list(ws.pending) == [{"type": "ping"}]
    assert content == "Final text 10" and not choices
    assert state["current_chapter"]["chapter_type"] == "conclusion"
    assert state["current_chapter_id"] == "end"


@pytest.mark.parametrize(
    "problem",
    ["progress_only", "no_number", "wrong_type", "empty_final_state", "no_final_id"],
)
async def test_conclusion_requires_numbered_state_and_final_state(generator, problem):
    messages = list(chapter_messages(10))
    chapter = messages[0]["state"]["current_chapter"]
    if problem == "progress_only":
        del messages[0]
    elif problem == "no_number":
        del chapter["chapter_number"]
    elif problem == "wrong_type":
        chapter["chapter_type"] = "story"
    elif problem == "empty_final_state":
        messages[-1]["state"] = {}
    elif problem == "no_final_id":
        del messages[-1]["state"]["current_chapter_id"]

    with pytest.raises(ValueError):
        await generator.process_chapter(
            ScriptedSocket(messages), 10, is_conclusion=True
        )


async def test_choices_require_an_interactive_chapter(generator):
    messages = list(chapter_messages(1))
    messages[0]["state"]["current_chapter"]["chapter_type"] = "summary"
    with pytest.raises(ValueError):
        await generator.process_chapter(ScriptedSocket(messages), 1)


async def test_summary_uses_nested_content(generator):
    ws = ScriptedSocket([SUMMARY_READY, SUMMARY_COMPLETE])
    content, state = await generator.process_summary(ws)
    assert content == SUMMARY_COMPLETE["state"]["current_chapter"]["content"]
    assert state["chapter_summaries"] == SUMMARY_COMPLETE["state"]["chapter_summaries"]


async def test_summary_must_follow_chapter_ten(generator):
    chapter = {**SUMMARY_COMPLETE["state"]["current_chapter"], "chapter_number": 3}
    summary = {"type": "summary_complete", "state": {"current_chapter": chapter}}
    with pytest.raises(ValueError):
        await generator.process_summary(ScriptedSocket([SUMMARY_READY, summary]))


@pytest.fixture
async def slow_socket(monkeypatch):
    """Advance ten seconds per frame without sleeping in real time."""
    loop = asyncio.get_running_loop()
    now = loop.time()
    monkeypatch.setattr(loop, "time", lambda: now)

    class SlowSocket(ScriptedSocket):
        async def recv(self):
            nonlocal now
            now += 10
            await asyncio.sleep(0)
            return await super().recv()

    return SlowSocket


@pytest.mark.parametrize("stage", ["chapter", "summary"])
async def test_pings_do_not_extend_deadlines(generator, slow_socket, stage):
    ws = slow_socket([{"type": "ping"}] * 40)
    with pytest.raises(asyncio.TimeoutError):
        if stage == "summary":
            await generator.process_summary(ws)
        else:
            await generator.process_chapter(ws, 10, is_conclusion=True)
    assert ws.pending


async def test_generator_allows_time_for_images_and_generation(generator, slow_socket):
    # The server can finish sending the previous illustration after choices.
    image_wait = [{"type": "ping"}] * 3 + [{"type": "chapter_image_update"}]
    ws = slow_socket([*image_wait, *chapter_messages(1)])
    content, choices, _ = await generator.process_chapter(ws, 1)
    assert content == "Final text 1" and len(choices) == 3

    ws = slow_socket([*image_wait, {"type": "ping"}, SUMMARY_READY, SUMMARY_COMPLETE])
    content, _ = await generator.process_summary(ws)
    assert content == SUMMARY_COMPLETE["state"]["current_chapter"]["content"]


async def test_generator_saves_complete_reusable_state(
    generator, monkeypatch, tmp_path
):
    ws = ScriptedSocket([*story_messages(), SUMMARY_READY, SUMMARY_COMPLETE])
    monkeypatch.setattr(
        generator, "establish_websocket_connection", AsyncMock(return_value=ws)
    )
    state = await generator.generate_all_chapters(STORY, TOPIC)

    assert ws.sent[0]["choice"] == "start" and ws.sent[0]["state"]
    assert len(ws.sent) == 11
    assert ws.sent[-1]["choice"] == "reveal_summary"
    assert ws.sent[-1]["state"]["current_chapter_id"] == "end"
    assert ws.closed
    (output,) = tmp_path.glob("logs/simulations/simulation_state_*.json")
    saved = AdventureState.model_validate_json(output.read_text())
    assert saved.chapters == state.chapters
    assert len(saved.chapters) == 11
    assert saved.current_chapter_id == "end"
    assert saved.planned_chapter_types == [
        ch.chapter_type for ch in saved.chapters[:10]
    ]
    assert (
        saved.chapters[2].response.chosen_answer == ws.sent[3]["choice"]["choice_text"]
    )
    assert saved.chapters[0].response.chosen_path == ws.sent[1]["choice"]["chosen_path"]
    assert saved.chapters[9].chapter_type == "conclusion"
    assert saved.chapters[9].content == "Final text 10"
    assert (
        saved.chapters[10].content
        == SUMMARY_COMPLETE["state"]["current_chapter"]["content"]
    )
    assert saved.chapter_summaries == SUMMARY_COMPLETE["state"]["chapter_summaries"]


@pytest.mark.parametrize(
    "messages",
    [
        [{"type": "error", "message": "generation failed"}],
        list(story_messages())[:-1],
        [*story_messages(), SUMMARY_READY],
        [*story_messages(), {"type": "save_failed", "message": "storage unavailable"}],
    ],
)
async def test_generator_does_not_publish_partial_runs(
    generator, monkeypatch, tmp_path, messages
):
    ws = ScriptedSocket(messages)
    monkeypatch.setattr(
        generator, "establish_websocket_connection", AsyncMock(return_value=ws)
    )
    result = await generator.generate_all_chapters(STORY, TOPIC)
    assert result is None
    assert ws.closed
    assert not list(tmp_path.glob("logs/simulations/simulation_state_*.json"))
