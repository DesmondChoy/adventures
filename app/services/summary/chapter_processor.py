"""
Chapter processing functionality for extracting and generating chapter summaries.
"""

import logging
from typing import Any

from app.models.story import AdventureState, ChapterType
from app.services.summary.helpers import ChapterTypeHelper

logger = logging.getLogger("summary_service.chapter_processor")


class ChapterProcessor:
    """Build read-only recap cards from the saved chapters."""

    @staticmethod
    def extract_chapter_summaries(state: AdventureState) -> list[dict[str, Any]]:
        """Extract chapter summaries with robust fallbacks.

        Args:
            state: The adventure state to process

        Returns:
            List of chapter summary objects
        """
        logger.info("\n=== Extracting Chapter Summaries ===")
        chapter_summaries = []

        # Check if we have stored chapter summaries
        existing_summaries = getattr(state, "chapter_summaries", [])
        existing_titles = getattr(state, "summary_chapter_titles", [])

        logger.info(
            f"Found {len(existing_summaries)} existing summaries and {len(existing_titles)} existing titles"
        )

        # Process each chapter in chapter number order, excluding SUMMARY chapters from user display
        user_chapters = [
            chapter
            for chapter in state.chapters
            if chapter.chapter_type != ChapterType.SUMMARY
        ]

        for chapter in sorted(user_chapters, key=lambda x: x.chapter_number):
            chapter_number = chapter.chapter_number
            logger.info(
                f"Processing chapter {chapter_number} of type {chapter.chapter_type}"
            )

            # Get or generate summary
            summary_text = ChapterProcessor._get_chapter_summary(
                chapter, chapter_number, existing_summaries
            )

            # Get or generate title
            title = ChapterProcessor._get_chapter_title(
                chapter_number, existing_titles, summary_text, chapter.chapter_type
            )

            # Get chapter type as string in a consistent format
            chapter_type_str = ChapterTypeHelper.get_chapter_type_string(
                chapter.chapter_type
            )

            # Validate chapter_type_str against known types
            valid_types = ["story", "lesson", "reflect", "conclusion", "summary"]
            if chapter_type_str not in valid_types:
                logger.warning(
                    f"Invalid chapter type: {chapter_type_str}, defaulting to 'story'"
                )
                chapter_type_str = "story"

            # Create summary object with snake_case keys (will be converted to camelCase at API boundary)
            summary_obj = {
                "number": chapter_number,
                "title": title,
                "summary": summary_text,
                "chapter_type": chapter_type_str,
            }

            logger.info(
                f"Created summary object for chapter {chapter_number} with type {chapter_type_str}"
            )
            chapter_summaries.append(summary_obj)

        # Final confirmation
        logger.info(
            f"Successfully extracted {len(chapter_summaries)} chapter summaries"
        )
        return chapter_summaries

    @staticmethod
    def _get_chapter_summary(chapter, chapter_number, existing_summaries):
        """Get or generate a summary for a chapter."""
        if (
            chapter_number <= len(existing_summaries)
            and existing_summaries[chapter_number - 1].strip()
        ):
            summary_text = existing_summaries[chapter_number - 1]
            logger.info(
                f"Using existing summary for chapter {chapter_number}: {summary_text[:50]}..."
            )
            return summary_text

        # FIXED: Removed problematic ChapterManager async call that caused "This event loop is already running" errors
        # The issue was calling run_until_complete() on an already running event loop
        # Summary generation should happen during the adventure flow, not during summary display
        logger.info(
            f"No existing summary for chapter {chapter_number}, using content-based fallback"
        )

        # Generate simple summary from content (fallback)
        summary_text = (
            f"{chapter.content[:150]}..."
            if len(chapter.content) > 150
            else chapter.content
        )
        logger.info(
            f"Generated fallback summary for chapter {chapter_number}: {summary_text[:50]}..."
        )
        return summary_text

    @staticmethod
    def _get_chapter_title(chapter_number, existing_titles, summary_text, chapter_type):
        """Get or generate a title for a chapter."""
        # Use existing title if available
        if (
            chapter_number <= len(existing_titles)
            and existing_titles[chapter_number - 1].strip()
        ):
            title = existing_titles[chapter_number - 1]
            logger.info(f"Using existing title for chapter {chapter_number}: {title}")
            return title

        # Try extracting title from summary (if it has title: content format)
        if ":" in summary_text and len(summary_text.split(":", 1)[0]) < 50:
            title = summary_text.split(":", 1)[0].strip()
            logger.info(f"Extracted title from summary: {title}")
            return title

        # Generate title based on chapter type
        chapter_type_str = ChapterTypeHelper.get_chapter_type_string(
            chapter_type
        ).capitalize()
        title = f"Chapter {chapter_number}: {chapter_type_str}"
        logger.info(f"Generated title based on chapter type: {title}")
        return title
