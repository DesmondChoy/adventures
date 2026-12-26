"""Local Memory Lane server. All overrides live in this Playwright subprocess."""

import asyncio
from base64 import b64encode
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import dotenv
import uvicorn
from fastapi import HTTPException
from pytest import MonkeyPatch

from tests.helpers.sqlite_state_storage import SQLiteAdventureStorage

SAVED_GAME = Path(__file__).with_name("chapter_10.json")
PLAYER = UUID("22222222-2222-4222-8222-222222222222")


def serve(storage: SQLiteAdventureStorage, patch: MonkeyPatch) -> None:
    # app and app.main load dotenv on import. Isolate them before either runs.
    patch.setattr(dotenv, "load_dotenv", lambda: False)
    patch.setenv("SECRET_KEY", "memory-lane-local")
    patch.setenv("SUPABASE_URL", "http://127.0.0.1:54321")
    patch.setenv("SUPABASE_ANON_KEY", "browser.test.anon")
    for key in ("SUPABASE_SERVICE_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
        patch.delenv(key, raising=False)

    from app.services.state_storage_service import StateStorageService

    # Install the in-memory store before the app acquires its singleton.
    patch.setattr(StateStorageService, "_instance", storage)
    patch.setattr(storage, "cleanup_expired_adventures", AsyncMock(), raising=False)

    from app.auth import dependencies
    from app.auth.supabase_auth import InvalidAccessToken
    from app.main import app
    from app.models.story import AdventureState, ChapterType
    from app.routers import summary_router, websocket_router
    from app.services.llm.factory import LLMServiceFactory
    from app.services.summary import service
    from app.services.websocket import choice_processor, image_generator, stream_handler

    async def verify(token: str) -> UUID:
        if token != "test-token":
            raise InvalidAccessToken
        return PLAYER

    patch.setattr(dependencies, "verify_supabase_access_token", verify)
    patch.setattr(websocket_router, "verify_supabase_access_token", verify)
    telemetry = MagicMock()
    telemetry.log_event = AsyncMock()
    telemetry.get_adventure_total_duration = AsyncMock(return_value="8 mins")
    patch.setattr(websocket_router, "TelemetryService", lambda: telemetry)
    for module in (choice_processor, stream_handler, summary_router, service):
        patch.setattr(module, "get_telemetry_service", lambda: telemetry)

    models = MagicMock(side_effect=AssertionError("Unexpected model request"))
    patch.setattr(LLMServiceFactory, "create_for_use_case", models)
    artwork = Path("app/static/images/stories/clockwork_sky_city.jpg")

    async def local_illustration(*_args):
        image = asyncio.get_running_loop().create_future()
        image.set_result(b64encode(artwork.read_bytes()).decode("ascii"))
        return [("chapter", image)]

    patch.setattr(image_generator, "generate_chapter_image", local_illustration)
    patch.setattr(
        choice_processor.chapter_manager,
        "generate_chapter_summary",
        AsyncMock(
            return_value={
                "title": "The Last Ferry Home",
                "summary": "You and Clever Squirrel lit the way home, and the first passenger off the sky ferry had a warm bun for each of you.",
            }
        ),
    )

    @app.post("/fixtures")
    async def start_at_conclusion(answers: list[str] | None = None):
        state = AdventureState.model_validate_json(SAVED_GAME.read_bytes())
        if answers is not None:
            lessons = [
                ch for ch in state.chapters if ch.chapter_type == ChapterType.LESSON
            ]
            if len(answers) != len(lessons):
                raise HTTPException(422, "Provide one answer per lesson")
            state.lesson_questions.clear()
            for lesson, answer in zip(lessons, answers, strict=True):
                if answer not in {
                    choice.text for choice in lesson.chapter_content.choices
                }:
                    raise HTTPException(
                        422, f"Invalid choice for chapter {lesson.chapter_number}"
                    )
                await choice_processor.process_lesson_response(
                    lesson, answer, state, AsyncMock()
                )

        adventure_id = str(uuid4())
        state.metadata.update(adventure_id=adventure_id, user_id=str(PLAYER))
        await storage.store_state(
            state.model_dump(mode="json"),
            new_adventure_id=adventure_id,
            user_id=PLAYER,
            explicit_is_complete=False,
        )
        return {"id": adventure_id}

    @app.get("/fixtures/{adventure_id}")
    async def read_checkpoint(adventure_id: str):
        record = await storage.get_adventure_record(adventure_id)
        if record is None:
            raise HTTPException(404)
        state = record["state_data"]
        return {
            "complete": record["is_complete"],
            "chapters": [ch["chapter_type"] for ch in state["chapters"]],
            "recaps": state["chapter_summaries"],
            "modelCalls": models.call_count,
        }

    uvicorn.run(app, host="127.0.0.1", port=8179, log_level="warning")


if __name__ == "__main__":
    with closing(SQLiteAdventureStorage()) as storage, MonkeyPatch.context() as patch:
        serve(storage, patch)
