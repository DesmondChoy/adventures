"""Shared WebSocket reads for the two adventure simulation commands."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from app.models.story import ChapterType

STORY_LENGTH = 10
# The server can spend 30 seconds on the preceding illustration before
# handling the next choice. Allow time for text generation and streaming too.
CHAPTER_TIMEOUT = 300
SUMMARY_TIMEOUT = 90


async def events(websocket, stage: str, timeout: float) -> AsyncIterator[dict | str]:
    """Keep one deadline per stage, including time spent on pings and images."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError
            raw = await asyncio.wait_for(websocket.recv(), timeout=remaining)
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = None
            # A word of prose can itself be valid JSON, for example a number.
            if not isinstance(data, dict) or "type" not in data:
                yield raw
            elif data["type"] == "ping":
                await asyncio.wait_for(
                    websocket.send(json.dumps({"type": "pong"})),
                    timeout=deadline - loop.time(),
                )
            elif data["type"] in {"error", "save_failed"}:
                raise RuntimeError(f"{stage}: {data.get('message') or data['type']}")
            else:
                yield data
        except asyncio.TimeoutError as error:
            raise asyncio.TimeoutError(f"Timed out waiting for {stage}") from error


async def read_chapter(
    websocket, number: int, *, is_conclusion: bool
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Read through choices, or through story_complete for the last chapter."""
    state = {}
    final_state = {}
    chunks = []
    choices = []
    async for event in events(websocket, f"chapter {number}", CHAPTER_TIMEOUT):
        if isinstance(event, str):
            chunks.append(event)
            continue

        kind = event["type"]
        if kind == "chapter_update":
            # send_story_complete repeats the chapter number without a state.
            if event.get("current_chapter", number) != number:
                raise ValueError(
                    f"Unexpected chapter update while waiting for chapter {number}"
                )
            if event.get("state"):
                state = event["state"]
        elif kind == "replace_content":
            chunks = [event["content"]]
        elif kind == "choices":
            choices = event.get("choices")
            if is_conclusion or not choices:
                raise ValueError(f"Invalid choices for chapter {number}")
            break
        elif kind == "story_complete":
            if not is_conclusion:
                raise ValueError(f"Story ended early at chapter {number}")
            final_state = event.get("state") or {}
            final_id = final_state.get("current_chapter_id")
            if not isinstance(final_id, str) or not final_id.strip():
                raise ValueError("Missing final state in story_complete")
            break

    chapter = state.get("current_chapter") or {}
    if chapter.get("chapter_number") != number:
        raise ValueError(f"Missing or mismatched state for chapter {number}")
    allowed_types = (
        (ChapterType.CONCLUSION,)
        if is_conclusion
        else (ChapterType.STORY, ChapterType.LESSON, ChapterType.REFLECT)
    )
    if chapter.get("chapter_type") not in allowed_types:
        raise ValueError(f"Unexpected chapter type for chapter {number}")
    content = "".join(chunks) or chapter.get("content")
    if not content or not content.strip():
        raise ValueError(f"Missing content for chapter {number}")
    return content, choices, {**state, **final_state, "current_chapter": chapter}


async def read_summary(websocket) -> tuple[str, dict[str, Any]]:
    """Require the final save acknowledgement followed by the summary payload."""
    state_id = None
    async for event in events(websocket, "summary", SUMMARY_TIMEOUT):
        if isinstance(event, str):
            continue
        if event["type"] == "summary_ready":
            state_id = event.get("state_id")
        elif event["type"] == "summary_complete":
            if not isinstance(state_id, str) or not state_id.strip():
                raise ValueError("Missing summary_ready with a saved state ID")
            state = event.get("state") or {}
            chapter = state.get("current_chapter") or {}
            content = chapter.get("content")
            if (
                chapter.get("chapter_type") != ChapterType.SUMMARY.value
                or chapter.get("chapter_number") != STORY_LENGTH + 1
            ):
                raise ValueError(
                    "Missing or mismatched summary chapter in summary_complete"
                )
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Missing summary content in summary_complete")
            return content, state
