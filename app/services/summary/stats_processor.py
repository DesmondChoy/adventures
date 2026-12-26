"""
Statistics processing functionality for calculating adventure statistics.
"""

import logging
from typing import Any

from app.models.story import AdventureState, ChapterType
from app.services.summary.helpers import ChapterTypeHelper

logger = logging.getLogger("summary_service.stats_processor")


class StatsProcessor:
    """Processes adventure statistics."""

    @staticmethod
    def calculate_adventure_statistics(
        state: AdventureState,
        questions: list[dict[str, Any]],
        time_spent: str | None = None,
    ) -> dict[str, Any]:
        """Calculate adventure statistics with safety checks.

        Args:
            state: The adventure state to process
            questions: List of extracted educational questions

        Returns:
            Dictionary with adventure statistics
        """
        logger.info("\n=== Calculating Adventure Statistics ===")

        # Count chapters by type
        chapter_counts = StatsProcessor._count_chapters_by_type(state)
        logger.info(f"Chapter type counts: {chapter_counts}")

        # Calculate educational statistics
        total_questions, correct_answers = StatsProcessor._calculate_question_stats(
            questions
        )
        logger.info(
            f"Raw statistics: questions={total_questions}, correct={correct_answers}"
        )

        # Count only user-visible chapters (excluding SUMMARY chapters)
        user_chapters = [
            chapter
            for chapter in state.chapters
            if chapter.chapter_type != ChapterType.SUMMARY
        ]
        chapters_completed = len(user_chapters)

        statistics = {
            "chapters_completed": chapters_completed,
            "questions_answered": total_questions,
            "time_spent": time_spent or "-- mins",
            "correct_answers": correct_answers,
        }

        logger.info(f"Final statistics: {statistics}")
        return statistics

    @staticmethod
    def _count_chapters_by_type(state: AdventureState) -> dict[str, int]:
        """Count the number of chapters by type."""
        chapter_counts = {}
        for chapter in state.chapters:
            chapter_type = ChapterTypeHelper.get_chapter_type_string(
                chapter.chapter_type
            )
            chapter_counts[chapter_type] = chapter_counts.get(chapter_type, 0) + 1
        return chapter_counts

    @staticmethod
    def _calculate_question_stats(questions: list[dict[str, Any]]) -> tuple[int, int]:
        """Calculate question statistics."""
        grades = [
            question["is_correct"]
            for question in questions
            if isinstance(question.get("is_correct"), bool)
            and isinstance(question.get("user_answer"), str)
            and question["user_answer"].strip()
        ]
        return len(grades), sum(grades)
