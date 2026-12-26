import logging
from typing import Any

from pydantic import ValidationError

from app.data.lesson_corrections import correct_saved_helium_lesson
from app.models.story import (
    AdventureState,
    ChapterData,
    ChapterType,
)
from app.services.chapter_manager import ChapterManager

logger = logging.getLogger("story_app")
_CHAPTER_TYPE_BY_VALUE = {
    chapter_type.value: chapter_type for chapter_type in ChapterType
}


class StateValidationError(Exception):
    """Raised when state validation fails."""


class ElementConsistencyError(Exception):
    """Raised when element consistency validation fails."""


class AdventureStateManager:
    def __init__(self):
        self.state: AdventureState | None = None
        self.chapter_manager = ChapterManager()  # Instantiate ChapterManager

    def initialize_state(
        self,
        story_length: int,
        lesson_topic: str,
        story_category: str,
        difficulty: str | None = None,
    ) -> AdventureState:
        """Initializes and returns a new AdventureState.

        Args:
            story_length: The number of chapters in the story
            lesson_topic: The topic of the lessons
            story_category: The selected story category
            difficulty: Optional difficulty level for lessons ("Reasonably Challenging" or "Very Challenging")

        Returns:
            The initialized AdventureState
        """
        # TODO: Implement difficulty toggle in UI to allow users to select difficulty level
        logger.debug(
            f"Initializing AdventureState with story_length: {story_length}, lesson_topic: {lesson_topic}, story_category: {story_category}, difficulty: {difficulty}"
        )
        self.state = self.chapter_manager.initialize_adventure_state(
            story_length, lesson_topic, story_category, difficulty
        )

        # Store difficulty in metadata if provided
        if difficulty:
            self.state.metadata["difficulty"] = difficulty
            logger.debug(f"Set difficulty level to: {difficulty}")

        return self.state

    def get_current_state(self) -> AdventureState | None:
        """Returns the current AdventureState."""
        return self.state

    def validate_element_consistency(self, chapter_data: dict[str, Any]) -> None:
        """Validates that story elements remain consistent throughout the adventure.

        Args:
            chapter_data: The chapter data to validate

        Raises:
            ElementConsistencyError: If element consistency validation fails
        """
        try:
            # Verify narrative elements are being used consistently
            content = chapter_data.get("content", "")
            for element_type, element in self.state.selected_narrative_elements.items():
                if element.lower() in content.lower():
                    logger.debug(f"Found narrative element {element_type}: {element}")

            # Check sensory details integration
            for detail_type, detail in self.state.selected_sensory_details.items():
                if detail.lower() in content.lower():
                    logger.debug(f"Found sensory detail {detail_type}: {detail}")

            # Verify theme and moral teaching alignment
            if self.state.selected_theme.lower() in content.lower():
                logger.debug(f"Theme found: {self.state.selected_theme}")
            if self.state.selected_moral_teaching.lower() in content.lower():
                logger.debug(
                    f"Moral teaching found: {self.state.selected_moral_teaching}"
                )

        except (AttributeError, TypeError) as error:
            logger.exception("Element consistency validation failed")
            raise ElementConsistencyError(
                f"Element consistency validation failed: {error}"
            ) from error

    def validate_plot_twist_progression(self, chapter_data: dict[str, Any]) -> None:
        """Validates that the plot twist develops appropriately based on story phase.

        Args:
            chapter_data: The chapter data to validate

        Raises:
            StateValidationError: If plot twist progression validation fails
        """
        try:
            current_phase = self.state.current_storytelling_phase
            content = chapter_data.get("content", "")
            plot_twist = self.state.selected_plot_twist
            chapter_number = chapter_data.get("chapter_number")
            validated_chapters = self.state.metadata.setdefault(
                "plot_twist_validated_chapters", []
            )
            if chapter_number in validated_chapters:
                return

            # Phase-specific validation
            if current_phase == "Exposition":
                # Should only have subtle hints
                if plot_twist.lower() in content.lower():
                    logger.warning("Plot twist too obvious in Exposition phase")
            elif current_phase == "Rising":
                # Should start connecting previous hints
                if not any(
                    hint in content.lower()
                    for hint in self.state.metadata.get("previous_hints", [])
                ):
                    logger.warning(
                        "Missing connection to previous hints in Rising phase"
                    )
            elif (
                current_phase == "Climax" and plot_twist.lower() not in content.lower()
            ):
                # Should have clear plot twist revelation
                logger.warning("Missing plot twist revelation in Climax phase")

            # Update hint tracking in metadata
            hints = self.state.metadata.get("previous_hints", [])
            hints.append(content)
            self.state.metadata["previous_hints"] = hints
            validated_chapters.append(chapter_number)

        except (AttributeError, TypeError) as error:
            logger.exception("Plot twist progression validation failed")
            raise StateValidationError(
                f"Plot twist progression validation failed: {error}"
            ) from error

    def update_agency_references(self, chapter_data: ChapterData) -> None:
        """Track references to the agency element in chapters.

        Args:
            chapter_data: The chapter data to check for agency references
        """
        if self.state is None or "agency" not in self.state.metadata:
            return

        agency = self.state.metadata["agency"]
        if not isinstance(agency, dict):
            logger.warning(
                "Cannot track agency references: agency metadata is invalid",
                extra={
                    "chapter_number": chapter_data.chapter_number,
                    "agency_metadata_type": type(agency).__name__,
                },
            )
            return

        content = chapter_data.content

        # Check if agency is referenced
        raw_agency_name = agency.get("name")
        agency_name = (
            raw_agency_name.strip() if isinstance(raw_agency_name, str) else ""
        )
        has_reference = bool(agency_name) and agency_name.lower() in content.lower()

        # Track references
        if "references" not in agency:
            agency["references"] = []

        agency["references"].append(
            {
                "chapter": chapter_data.chapter_number,
                "has_reference": has_reference,
                "chapter_type": chapter_data.chapter_type.value,
            }
        )

        # Log warning if no reference found
        if not has_reference:
            logger.warning(
                f"No reference to agency element ({agency_name}) found in chapter {chapter_data.chapter_number}"
            )
        else:
            logger.debug(
                f"Found reference to agency element ({agency_name}) in chapter {chapter_data.chapter_number}"
            )

    def update_character_visuals(
        self,
        state: AdventureState,
        updated_visuals: dict[str, str],
        chapter_number: int | None = None,
        *,
        replace_existing: bool = False,
    ) -> None:
        """Update character visuals dictionary in the AdventureState.

        Args:
            state: The current adventure state
            updated_visuals: Dictionary with updated character visual descriptions
        """
        # Get chapter number for logging
        chapter_number = chapter_number or len(state.chapters)

        if not updated_visuals:
            logger.warning(
                f"[CHAPTER {chapter_number}] No updated character visuals to apply"
            )
            return

        # Ensure the character_visuals attribute exists in state
        if not hasattr(state, "character_visuals"):
            logger.warning(
                f"[CHAPTER {chapter_number}] State doesn't have character_visuals attribute, creating it"
            )
            # Add the attribute dynamically
            state.character_visuals = {}

        # Get the current visuals
        current_visuals = getattr(state, "character_visuals", {})

        # Ensure it's a dictionary
        if not isinstance(current_visuals, dict):
            logger.warning(
                f"[CHAPTER {chapter_number}] character_visuals is not a dictionary (type: {type(current_visuals)}), reinitializing"
            )
            state.character_visuals = {}
            current_visuals = state.character_visuals

        logger.info(
            f"[CHAPTER {chapter_number}] AdventureState.character_visuals AFTER update:"
        )

        if replace_existing:
            removed = set(current_visuals) - set(updated_visuals)
            state.character_visuals = dict(updated_visuals)
            logger.info(
                "Replaced character visuals from validated extraction",
                extra={
                    "chapter_number": chapter_number,
                    "character_count": len(updated_visuals),
                    "removed_character_count": len(removed),
                },
            )
            return

        if not current_visuals:
            logger.info(
                f"[CHAPTER {chapter_number}] Initializing character_visuals with first updates"
            )
            state.character_visuals = updated_visuals

            # Log all new entries
            for char_name, description in updated_visuals.items():
                logger.debug(
                    f'[CHAPTER {chapter_number}] NEW: "{char_name}" - "{description}"'
                )

            logger.info(
                f"[CHAPTER {chapter_number}] Summary: {len(updated_visuals)} new, 0 updated, 0 unchanged"
            )
            return

        # Update with new or changed visuals
        new_count = 0
        updates_count = 0
        unchanged_count = 0

        for char_name, visual_desc in updated_visuals.items():
            # New character
            if char_name not in current_visuals:
                current_visuals[char_name] = visual_desc
                new_count += 1
                logger.debug(
                    f'[CHAPTER {chapter_number}] NEW: "{char_name}" - "{visual_desc}"'
                )
            # Updated character
            elif current_visuals[char_name] != visual_desc:
                old_desc = current_visuals[char_name]
                current_visuals[char_name] = visual_desc
                updates_count += 1
                logger.debug(f'[CHAPTER {chapter_number}] UPDATED: "{char_name}"')
                logger.debug(f'[CHAPTER {chapter_number}]   BEFORE: "{old_desc}"')
                logger.debug(f'[CHAPTER {chapter_number}]   AFTER:  "{visual_desc}"')
            # Unchanged character
            else:
                unchanged_count += 1
                logger.debug(
                    f'[CHAPTER {chapter_number}] UNCHANGED: "{char_name}" - "{visual_desc}"'
                )

        logger.info(
            f"[CHAPTER {chapter_number}] Summary: {new_count} new, {updates_count} updated, {unchanged_count} unchanged"
        )

    async def append_new_chapter(self, chapter_data: ChapterData) -> None:
        """Appends a new chapter to the AdventureState."""
        if self.state is None:
            raise ValueError("State not initialized.")

        logger.info(
            f"[CHAPTER CREATION] Appending new chapter: {chapter_data.chapter_number}"
        )
        logger.info(f"[CHAPTER CREATION] Chapter type: {chapter_data.chapter_type}")
        logger.info(
            f"[CHAPTER CREATION] Current chapters before append: {len(self.state.chapters)}"
        )
        logger.info(
            f"[CHAPTER CREATION] Current storytelling phase: {self.state.current_storytelling_phase}"
        )

        if chapter_data.chapter_type != ChapterType.SUMMARY:
            chapter_payload = chapter_data.model_dump(mode="json")
            self.validate_element_consistency(chapter_payload)
            self.validate_plot_twist_progression(chapter_payload)

        # Track agency references in the new chapter
        self.update_agency_references(chapter_data)

        # Append the chapter to the state
        async with self.state.chapters_lock:
            self.state.chapters.append(chapter_data)

        logger.info(
            f"[CHAPTER CREATION] Chapter appended! Total chapters now: {len(self.state.chapters)}"
        )

        user_visible_count = len(
            [
                chapter
                for chapter in self.state.chapters
                if chapter.chapter_type != ChapterType.SUMMARY
            ]
        )

        # CHECK IF ADVENTURE SHOULD BE COMPLETE
        if chapter_data.chapter_type == ChapterType.SUMMARY:
            logger.info(
                "[CHAPTER CREATION] Internal SUMMARY chapter appended after completion "
                f"({user_visible_count}/{self.state.story_length} visible chapters)"
            )
        elif user_visible_count >= self.state.story_length:
            logger.info(
                "[CHAPTER CREATION] Adventure reached target length "
                f"({user_visible_count}/{self.state.story_length})"
            )
            if chapter_data.chapter_type == ChapterType.CONCLUSION:
                logger.info(
                    "[CHAPTER CREATION] Final user-visible chapter is CONCLUSION - "
                    "adventure should be complete!"
                )
            else:
                logger.warning(
                    "[CHAPTER CREATION] Final user-visible chapter is "
                    f"{chapter_data.chapter_type} instead of CONCLUSION!"
                )
        else:
            logger.info(
                "[CHAPTER CREATION] Adventure not complete yet "
                f"({user_visible_count}/{self.state.story_length})"
            )

    async def reconstruct_state_from_storage(
        self, stored_state: dict[str, Any]
    ) -> AdventureState | None:
        """Reconstruct an AdventureState object from stored state data.

        This method handles retrieving state from storage and properly reconstructing it,
        ensuring all required fields have valid values that pass validation.

        Args:
            stored_state: The state data retrieved from storage

        Returns:
            A properly reconstructed AdventureState object, or None if reconstruction fails
        """
        if not stored_state:
            logger.error("Cannot reconstruct state: stored_state is empty or None")
            return None

        try:
            logger.info("Reconstructing AdventureState from stored data")
            stored_state = correct_saved_helium_lesson(stored_state)
            logger.debug(f"Stored state keys: {list(stored_state.keys())}")

            # Ensure required narrative elements are present
            narrative_elements = stored_state.get("selected_narrative_elements", {})
            if not narrative_elements or not isinstance(narrative_elements, dict):
                logger.warning("Missing or invalid narrative elements, using defaults")
                narrative_elements = {
                    "settings": "Default Setting",
                    "characters": "Default Characters",
                    "objects": "Default Objects",
                    "events": "Default Events",
                }
            elif not all(
                k in narrative_elements
                for k in ["settings", "characters", "objects", "events"]
            ):
                # Fill in any missing keys with defaults
                defaults = {
                    "settings": "Default Setting",
                    "characters": "Default Characters",
                    "objects": "Default Objects",
                    "events": "Default Events",
                }
                for key, default_value in defaults.items():
                    if key not in narrative_elements:
                        narrative_elements[key] = default_value
                        logger.warning(
                            f"Added missing narrative element '{key}' with default value"
                        )

            # Ensure required sensory details are present
            sensory_details = stored_state.get("selected_sensory_details", {})
            if not sensory_details or not isinstance(sensory_details, dict):
                logger.warning("Missing or invalid sensory details, using defaults")
                sensory_details = {
                    "visuals": "Default Visual",
                    "sounds": "Default Sound",
                    "smells": "Default Smell",
                    "textures": "Default Texture",
                }
            elif not all(
                k in sensory_details
                for k in ["visuals", "sounds", "smells", "textures"]
            ):
                # Fill in any missing keys with defaults
                defaults = {
                    "visuals": "Default Visual",
                    "sounds": "Default Sound",
                    "smells": "Default Smell",
                    "textures": "Default Texture",
                }
                for key, default_value in defaults.items():
                    if key not in sensory_details:
                        sensory_details[key] = default_value
                        logger.warning(
                            f"Added missing sensory detail '{key}' with default value"
                        )

            # Ensure required string fields are not empty
            required_string_fields = {
                "selected_theme": "Adventure Theme",
                "selected_moral_teaching": "Moral Teaching",
                "selected_plot_twist": "Plot Twist",
                "current_storytelling_phase": "Conclusion",
            }

            for field, default_value in required_string_fields.items():
                if field not in stored_state or not stored_state[field]:
                    logger.warning(
                        f"Missing or empty required field '{field}', using default value"
                    )
                    stored_state[field] = default_value

            # Ensure chapters array exists and is properly formatted
            chapters = stored_state.get("chapters", [])
            if not isinstance(chapters, list):
                logger.warning("Invalid chapters format, using empty list")
                chapters = []

            # Process chapters to ensure they have valid chapter_content
            for chapter in chapters:
                # Ensure chapter_content exists and has required fields
                if "chapter_content" not in chapter or not chapter["chapter_content"]:
                    logger.warning(
                        f"Missing chapter_content for chapter {chapter.get('chapter_number', 'unknown')}, creating default"
                    )
                    chapter["chapter_content"] = {
                        "content": chapter.get("content", ""),
                        "choices": [],
                    }
                elif "choices" not in chapter["chapter_content"]:
                    logger.warning(
                        f"Missing choices in chapter_content for chapter {chapter.get('chapter_number', 'unknown')}, creating empty list"
                    )
                    chapter["chapter_content"]["choices"] = []

                # Handle chapter_type case sensitivity and ensure chapter 10 is CONCLUSION
                if "chapter_type" in chapter:
                    chapter_number = chapter.get("chapter_number", 0)

                    # Log the original chapter type for debugging
                    logger.debug(
                        f"Original chapter_type for chapter {chapter_number}: {chapter['chapter_type']} (type: {type(chapter['chapter_type'])})"
                    )

                    # Convert chapter_type to proper ChapterType enum
                    if isinstance(chapter["chapter_type"], str):
                        chapter_type_str = chapter["chapter_type"].lower()
                        logger.debug(
                            f"Converted chapter_type to lowercase: {chapter_type_str}"
                        )

                        mapped_type = _CHAPTER_TYPE_BY_VALUE.get(chapter_type_str)
                        if mapped_type is None:
                            logger.warning(
                                f"Unrecognized chapter_type '{chapter_type_str}' for chapter {chapter_number}, defaulting to STORY"
                            )
                            mapped_type = ChapterType.STORY
                        chapter["chapter_type"] = mapped_type
                        logger.debug(
                            f"Mapped chapter {chapter_number} type to {mapped_type.value}"
                        )

                # Special handling for the last chapter - force it to be CONCLUSION
                chapter_number = chapter.get("chapter_number")
                if chapter_number == stored_state.get("story_length", 10):
                    logger.info(
                        f"Setting last chapter {chapter_number} type to ChapterType.CONCLUSION (was: {chapter.get('chapter_type', 'unknown')})"
                    )
                    chapter["chapter_type"] = ChapterType.CONCLUSION

                # For story chapters, ensure exactly 3 choices
                if (
                    chapter.get("chapter_type") == ChapterType.STORY
                    and len(chapter["chapter_content"]["choices"]) != 3
                ):
                    logger.warning(
                        f"Story chapter {chapter.get('chapter_number', 'unknown')} has {len(chapter['chapter_content']['choices'])} choices, adjusting to 3"
                    )
                    choices = chapter["chapter_content"]["choices"][:3]
                    while len(choices) < 3:
                        choices.append(
                            {
                                "text": f"Option {len(choices) + 1}",
                                "next_chapter": f"chapter_{chapter.get('chapter_number', 0)}_{len(choices)}",
                            }
                        )
                    chapter["chapter_content"]["choices"] = choices

            # Ensure other required fields exist
            if "story_length" not in stored_state:
                stored_state["story_length"] = 10
                logger.warning("Missing story_length, using default value of 10")

            # Handle planned_chapter_types - ensure they exist and are converted to ChapterType enum
            if (
                "planned_chapter_types" not in stored_state
                or not stored_state["planned_chapter_types"]
            ):
                # CORRUPTION FIX: If we have existing chapters but no planned_chapter_types,
                # attempt to reconstruct the sequence from chapter content and types
                if chapters and len(chapters) > 0:
                    logger.warning(
                        f"CORRUPTION DETECTED: Adventure has {len(chapters)} chapters but missing planned_chapter_types - attempting reconstruction"
                    )

                    # Try to reconstruct planned_chapter_types by analyzing existing chapters
                    reconstructed_types = []
                    for i, chapter in enumerate(chapters):
                        chapter_number = chapter.get("chapter_number", i + 1)
                        chapter_content = chapter.get("content", "")
                        chapter_question = chapter.get("question")
                        current_type = chapter.get("chapter_type", "story")

                        # Determine correct type based on content analysis
                        if chapter_number == stored_state.get("story_length", 10):
                            # Last chapter should be CONCLUSION
                            correct_type = ChapterType.CONCLUSION
                            chapter["chapter_type"] = "conclusion"
                            logger.info(
                                f"CORRUPTION FIX: Set chapter {chapter_number} to CONCLUSION"
                            )
                        elif chapter_question is not None:
                            # Has a question - should be LESSON
                            correct_type = ChapterType.LESSON
                            chapter["chapter_type"] = "lesson"
                            logger.info(
                                f"CORRUPTION FIX: Set chapter {chapter_number} to LESSON (has question)"
                            )
                        elif (
                            "reflect" in chapter_content.lower()
                            or "reflection" in chapter_content.lower()
                        ):
                            # Content suggests reflection - should be REFLECT
                            correct_type = ChapterType.REFLECT
                            chapter["chapter_type"] = "reflect"
                            logger.info(
                                f"CORRUPTION FIX: Set chapter {chapter_number} to REFLECT (reflection content)"
                            )
                        else:
                            # Default to STORY
                            correct_type = ChapterType.STORY
                            chapter["chapter_type"] = "story"
                            if current_type != "story":
                                logger.info(
                                    f"CORRUPTION FIX: Set chapter {chapter_number} to STORY"
                                )

                        reconstructed_types.append(correct_type)

                    # If we can't reconstruct the full sequence properly, regenerate it
                    story_length = stored_state.get("story_length", 10)
                    if len(reconstructed_types) < story_length:
                        logger.warning(
                            f"CORRUPTION FIX: Could only reconstruct {len(reconstructed_types)}/{story_length} types - regenerating proper distribution"
                        )
                        try:
                            # Use proper chapter distribution instead of defaulting to STORY
                            available_questions = 3  # Default minimum
                            proper_types = ChapterManager.determine_chapter_types(
                                story_length, available_questions
                            )

                            # Preserve any existing chapter types we successfully identified
                            for i, existing_type in enumerate(reconstructed_types):
                                if i < len(proper_types):
                                    proper_types[i] = existing_type

                            reconstructed_types = proper_types
                            logger.warning(
                                f"CORRUPTION FIX: Used proper chapter distribution: {[ct.value for ct in reconstructed_types]}"
                            )
                        except ValueError as error:
                            logger.error(
                                f"CORRUPTION FIX: Failed to generate proper types: {error}"
                            )
                            # Fallback: extend with minimal valid sequence
                            while len(reconstructed_types) < story_length:
                                if len(reconstructed_types) == story_length - 1:
                                    reconstructed_types.append(ChapterType.CONCLUSION)
                                else:
                                    reconstructed_types.append(ChapterType.STORY)

                    stored_state["planned_chapter_types"] = reconstructed_types
                    logger.warning(
                        f"CORRUPTION FIX: Reconstructed planned_chapter_types from {len(chapters)} existing chapters"
                    )
                    logger.info(
                        f"CORRUPTION FIX: Reconstructed sequence: {[ct.value for ct in reconstructed_types]}"
                    )
                else:
                    # Use ChapterType enum values for default sequence (no existing chapters)
                    stored_state["planned_chapter_types"] = [
                        ChapterType.STORY,
                        ChapterType.LESSON,
                        ChapterType.STORY,
                        ChapterType.LESSON,
                        ChapterType.REFLECT,
                        ChapterType.STORY,
                        ChapterType.LESSON,
                        ChapterType.STORY,
                        ChapterType.LESSON,
                        ChapterType.CONCLUSION,
                    ]
                    logger.warning(
                        "Missing planned_chapter_types, using default sequence"
                    )
            else:
                # Convert existing planned_chapter_types to ChapterType enum
                planned_chapter_types = []
                for chapter_type in stored_state["planned_chapter_types"]:
                    if isinstance(chapter_type, str):
                        # Convert string to ChapterType enum
                        chapter_type_str = chapter_type.lower()
                        mapped_type = _CHAPTER_TYPE_BY_VALUE.get(chapter_type_str)
                        if mapped_type is None:
                            logger.warning(
                                f"Unrecognized planned chapter type: {chapter_type_str}, using STORY"
                            )
                            mapped_type = ChapterType.STORY
                        planned_chapter_types.append(mapped_type)
                    else:
                        # Keep as is if already a ChapterType enum
                        planned_chapter_types.append(chapter_type)

                stored_state["planned_chapter_types"] = planned_chapter_types
                logger.info("Converted planned_chapter_types to ChapterType enums")

            if "metadata" not in stored_state:
                stored_state["metadata"] = {}
                logger.warning("Missing metadata, using empty dict")

            # Generate chapter summaries if they don't exist
            chapter_summaries = stored_state.get("chapter_summaries", [])
            summary_chapter_titles = stored_state.get("summary_chapter_titles", [])

            # REMOVED: Summary generation during state reconstruction
            # State reconstruction should be read-only and never modify stored data
            # All summaries should be generated during the adventure flow, not during reconstruction
            if (not chapter_summaries or len(chapter_summaries) == 0) and chapters:
                logger.warning(
                    "No chapter summaries found during reconstruction - using empty lists. "
                    "Summaries should have been generated during adventure flow."
                )
                chapter_summaries = []
                summary_chapter_titles = []

            # REMOVED: Lesson question extraction during state reconstruction
            # State reconstruction should be read-only and never modify stored data
            # All lesson questions should be captured during the adventure flow, not during reconstruction
            lesson_questions = stored_state.get("lesson_questions", [])

            if (not lesson_questions or len(lesson_questions) == 0) and chapters:
                logger.warning(
                    "No lesson questions found during reconstruction - using empty list. "
                    "Questions should have been captured during adventure flow."
                )
                lesson_questions = []

            # Create a valid state with all required fields
            valid_state = {
                "current_chapter_id": stored_state.get("current_chapter_id", ""),
                "chapters": chapters,
                "story_length": stored_state["story_length"],
                "selected_narrative_elements": narrative_elements,
                "selected_sensory_details": sensory_details,
                "selected_theme": stored_state["selected_theme"],
                "selected_moral_teaching": stored_state["selected_moral_teaching"],
                "selected_plot_twist": stored_state["selected_plot_twist"],
                "protagonist_description": stored_state.get(
                    "protagonist_description", ""
                ),
                "protagonist_name": stored_state.get("protagonist_name", ""),
                "character_visuals": stored_state.get("character_visuals", {}),
                "planned_chapter_types": stored_state["planned_chapter_types"],
                "current_storytelling_phase": stored_state[
                    "current_storytelling_phase"
                ],
                "chapter_summaries": stored_state.get(
                    "chapter_summaries", chapter_summaries
                ),
                "summary_chapter_titles": stored_state.get(
                    "summary_chapter_titles", summary_chapter_titles
                ),
                "lesson_questions": stored_state.get(
                    "lesson_questions", lesson_questions
                ),
                "metadata": stored_state["metadata"],
            }

            # Convert the valid state dict to an AdventureState object
            try:
                reconstructed_state = AdventureState.model_validate(valid_state)
                logger.info(
                    "Successfully reconstructed AdventureState from stored data"
                )
                self.state = reconstructed_state  # Set the internal state
                return self.state  # Return the set state
            except ValidationError as error:
                logger.error(
                    f"Error creating AdventureState from valid_state: {error!s}"
                )
                logger.debug(f"Valid state that caused error: {valid_state}")
                return None

        except (AttributeError, KeyError, TypeError, ValueError) as error:
            logger.error(f"Error reconstructing state from storage: {error!s}")
            return None
