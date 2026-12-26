"""
Main service class for managing adventure summaries.
"""

import logging
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from app.models.story import AdventureState, ChapterType, LessonResponse
from app.services.adventure_state_manager import AdventureStateManager
from app.services.state_storage_service import StateStorageService, has_final_chapter
from app.services.summary.chapter_processor import ChapterProcessor
from app.services.summary.dto import AdventureSummaryDTO
from app.services.summary.exceptions import (
    IncompleteAdventureError,
    StateNotFoundError,
    SummaryGenerationError,
)
from app.services.summary.helpers import ChapterTypeHelper
from app.services.summary.question_processor import QuestionProcessor
from app.services.summary.stats_processor import StatsProcessor
from app.services.telemetry_service import get_telemetry_service

logger = logging.getLogger("summary_service")


class SummaryService:
    """Service for generating and retrieving adventure summaries."""

    def __init__(self, state_storage_service: StateStorageService):
        """Initialize the summary service.

        Args:
            state_storage_service: Service for storing and retrieving state
        """
        self.state_storage_service = state_storage_service

    async def get_adventure_state_from_id(self, state_id: str) -> AdventureState:
        record = await self.state_storage_service.get_adventure_record(state_id)
        if not record:
            raise StateNotFoundError("Adventure not found")
        return await self.reconstruct_summary_state(record)

    @staticmethod
    async def reconstruct_summary_state(record: dict) -> AdventureState:
        """Validate the original ending before resume logic can repair chapter types."""
        data = record.get("state_data")
        if not isinstance(data, dict):
            raise SummaryGenerationError("Invalid adventure state data")
        if (
            record.get("is_complete") is not True
            or data.get("summary_pending")
            or not has_final_chapter(data.get("chapters"))
        ):
            raise IncompleteAdventureError(
                "Finish the adventure before viewing its summary."
            )

        # Tolerate damage to optional review data without changing the saved state
        # or relaxing validation of a live adventure.
        data = dict(data)
        rows = data.get("lesson_questions")
        data["lesson_questions"] = (
            [row for row in rows if isinstance(row, dict)]
            if isinstance(rows, list)
            else []
        )
        for key in ("chapter_summaries", "summary_chapter_titles"):
            values = data.get(key)
            # The index identifies the chapter. Keep gaps in place.
            data[key] = (
                [value if isinstance(value, str) else "" for value in values]
                if isinstance(values, list)
                else []
            )
        metadata = data.get("metadata")
        data["metadata"] = dict(metadata) if isinstance(metadata, dict) else {}
        # Simulation exports use a top-level field that AdventureState does not store.
        if isinstance(data.get("simulation_metadata"), dict):
            data["metadata"]["simulation_metadata"] = data["simulation_metadata"]

        chapters = []
        for original in data["chapters"]:
            if not isinstance(original, dict):
                raise SummaryGenerationError("Invalid chapter data")
            chapter = original.copy()
            if ChapterTypeHelper.is_lesson_chapter(chapter.get("chapter_type")):
                if not isinstance(chapter.get("question"), dict):
                    chapter["question"] = None
                response = chapter.get("response")
                if isinstance(response, dict) and not response.get("question"):
                    # Some older saves keep the question only on the chapter.
                    response = {**response, "question": chapter["question"]}
                if response is not None:
                    try:
                        chapter["response"] = LessonResponse.model_validate(
                            response, strict=True
                        ).model_dump()
                    except ValidationError:
                        chapter["response"] = None
            chapters.append(chapter)
        data["chapters"] = chapters
        if not data.get("planned_chapter_types"):
            data["planned_chapter_types"] = [
                ch.get("chapter_type", "story") for ch in chapters
            ]

        state = await AdventureStateManager().reconstruct_state_from_storage(data)
        if state is None:
            raise SummaryGenerationError("Could not reconstruct the saved adventure.")
        return state

    @staticmethod
    async def format_adventure_summary_data(
        state: AdventureState, adventure_id: str | None = None
    ) -> dict[str, Any]:
        """Format recorded answers and recaps for the summary application."""
        try:
            recaps = ChapterProcessor.extract_chapter_summaries(state)
            if not recaps or recaps[-1]["chapter_type"] != ChapterType.CONCLUSION:
                raise SummaryGenerationError("Missing final conclusion")

            # The React cards always render a learner answer and a grade. Prompts
            # without a recorded response belong outside that review.
            questions = [
                q
                for q in QuestionProcessor.extract_educational_questions(state)
                if "user_answer" in q
            ]
            time_spent = "-- mins"
            if adventure_id:
                try:
                    time_spent = (
                        await get_telemetry_service().get_adventure_total_duration(
                            UUID(adventure_id)
                        )
                    )
                except Exception as error:  # noqa: BLE001 - telemetry failures must not hide recaps
                    logger.warning("Could not load adventure duration: %s", error)
            return AdventureSummaryDTO(
                chapter_summaries=recaps,
                educational_questions=questions,
                statistics=StatsProcessor.calculate_adventure_statistics(
                    state, questions, time_spent
                ),
            ).to_dict()
        except SummaryGenerationError:
            raise
        except Exception as error:
            raise SummaryGenerationError(
                "Could not format the saved adventure."
            ) from error

    async def store_adventure_state(
        self,
        state_data: dict[str, Any],
        adventure_id: str | None = None,
        user_id: UUID | None = None,
    ) -> str:
        """Store adventure state with enhanced processing.

        Args:
            state_data: The adventure state data to store
            adventure_id: Optional ID of an existing adventure to update

        Returns:
            The ID of the stored state

        Raises:
            SummaryGenerationError: If there was an error processing or storing the state
        """
        try:
            for key in (
                "chapter_summaries",
                "summary_chapter_titles",
                "lesson_questions",
            ):
                if state_data.get(key) is None:
                    state_data[key] = []

            if user_id:
                metadata = state_data.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                    state_data["metadata"] = metadata
                metadata["user_id"] = str(user_id)

            # Store the enhanced state
            state_id = await self.state_storage_service.store_state(
                state_data, adventure_id=adventure_id, user_id=user_id
            )
            if adventure_id:
                logger.info(f"Successfully updated enhanced state with ID: {state_id}")
            else:
                logger.info(
                    f"Successfully stored new enhanced state with ID: {state_id}"
                )
            return state_id
        except Exception as error:
            raise SummaryGenerationError(
                f"Error storing adventure state: {error}"
            ) from error
