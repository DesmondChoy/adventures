import asyncio
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from starlette.websockets import WebSocketDisconnect

from app.models.story import AdventureState, ChapterContent, ChapterType
from app.services.chapter_manager import ChapterManager
from app.services.character_sheet import (
    await_character_sheet,
    build_chapter_prompt_with_sheet,
    get_character_sheet,
)
from app.services.image_generation_service import ImageGenerationService

logger = logging.getLogger("story_app")
_image_service: Optional[ImageGenerationService] = None
chapter_manager = ChapterManager()


def _image_llm_context(
    state: AdventureState,
    chapter_number: int,
    chapter_type: Optional[ChapterType] = None,
) -> Dict[str, Any]:
    if chapter_type is None and 0 < chapter_number <= len(
        state.planned_chapter_types
    ):
        planned_type = state.planned_chapter_types[chapter_number - 1]
        chapter_type = (
            planned_type
            if isinstance(planned_type, ChapterType)
            else ChapterType(planned_type)
        )
    return {
        "adventure_id": state.metadata.get("adventure_id"),
        "chapter_number": chapter_number,
        "chapter_type": chapter_type.value if chapter_type else None,
    }


def get_image_service() -> ImageGenerationService:
    """Create the image client only when image generation starts."""
    global _image_service
    if _image_service is None:
        _image_service = ImageGenerationService()
    return _image_service


def cancel_pending_image_tasks(
    image_tasks: List[Tuple[Any, asyncio.Task]],
) -> None:
    """Cancel image tasks that no longer have a connected client to receive them."""
    for _, task in image_tasks:
        if not task.done():
            task.cancel()


async def start_image_generation_tasks(
    current_chapter_number: int,
    chapter_type: ChapterType,
    chapter_content: ChapterContent,
    state: AdventureState,
) -> List[Tuple[Any, asyncio.Task]]:
    """Start image generation tasks for the chapter."""
    image_tasks = []

    # For Chapter 1, generate images for agency choices
    if current_chapter_number == 1 and chapter_type == ChapterType.STORY:
        image_tasks = await generate_agency_images(chapter_content, state)
    # For chapters after the first, generate a single image based on current chapter content
    elif current_chapter_number > 1:
        image_tasks = await generate_chapter_image(
            current_chapter_number,
            state,
            chapter_content,
        )
    else:
        logger.warning(
            f"No image tasks started for chapter {current_chapter_number}, type: {chapter_type}"
        )

    logger.info(
        f"Started {len(image_tasks)} image tasks for chapter {current_chapter_number}"
    )
    return image_tasks


async def generate_agency_images(
    chapter_content: ChapterContent, state: AdventureState
) -> List[Tuple[int, asyncio.Task]]:
    """Generate images for agency choices in Chapter 1.

    This function handles the special case of Chapter 1 agency choice images.
    For agency choices, we focus *only* on the agency item/companion/ability/profession itself,
    using its visual description plus atmospheric sensory detail.

    Args:
        chapter_content: The chapter content with choices
        state: The current adventure state

    Returns:
        A list of tuples with choice indexes and image generation tasks
    """
    logger.info("Starting image generation for Chapter 1 agency choices")
    image_tasks = []

    agency_lookup = build_agency_lookup()

    if not chapter_content.choices:
        logger.error("No choices found in chapter content")
        return image_tasks

    image_service = get_image_service()

    story_visual_sensory_detail = state.selected_sensory_details.get("visuals", "")

    for i, choice in enumerate(chapter_content.choices):
        try:
            original_option = find_matching_agency_option(choice.text, agency_lookup)

            if original_option:
                visual_match = re.search(r"\[(.*?)\]", original_option)
                visual_details = ""
                if visual_match:
                    visual_details = visual_match.group(1)

                agency_name = original_option.split("[")[0].strip()

                prompt = f"Fantasy illustration of {agency_name} - {visual_details}. The background has subtle elements of {story_visual_sensory_detail}"
            else:
                prompt = f"Fantasy illustration of {choice.text}. The background has subtle hints of: {story_visual_sensory_detail}"

            # Create the image generation task - no need to log prompts here as they'll be logged in the image service
            image_tasks.append(
                (
                    i,
                    asyncio.create_task(
                        image_service.generate_image_async(
                            prompt,
                            context={
                                **_image_llm_context(
                                    state, 1, ChapterType.STORY
                                ),
                                "choice_index": i,
                            },
                        )
                    ),
                )
            )
            logger.info(f"Started image generation task for choice {i + 1}")
        except Exception as e:
            logger.error(f"Error generating image for choice {i + 1}: {str(e)}")
            continue

    return image_tasks


def build_agency_lookup() -> Dict[str, str]:
    """Build a lookup dictionary of agency options."""
    names = {}
    aliases = {}
    try:
        from app.services.llm.prompt_templates import categories

        for options in categories.values():
            for option in options:
                name = option.split("[", 1)[0].strip().lower()
                names.setdefault(name, option)
                # Only meaningful words can serve as aliases, e.g. "lantern".
                for part in name.split():
                    if len(part) > 3:
                        aliases[part] = option
    except Exception as e:
        logger.error(f"Error building agency lookup: {e}")
        return {}

    # Full names take precedence, even if an alias occurs earlier in the choice.
    for key, option in aliases.items():
        names.setdefault(key, option)
    return names


def find_matching_agency_option(
    choice_text: str, agency_lookup: Dict[str, str]
) -> Optional[str]:
    """Find a matching agency option for the given choice text."""
    try:
        clean_text = choice_text.lower()
        for key, option in agency_lookup.items():
            if key in clean_text:
                return option
    except Exception as e:
        logger.error(f"Error finding agency option: {e}")

    return None


async def generate_chapter_image(
    current_chapter_number: int,
    state: AdventureState,
    chapter_content: Optional[ChapterContent] = None,
) -> List[Tuple[str, asyncio.Task]]:
    """Prefer inline scenes and a locked portrait, falling back to text generation.

    Args:
        current_chapter_number: The chapter number
        state: The current adventure state
        chapter_content: The exact chapter to illustrate when it has not yet
            been appended to state.

    Returns:
        A list of tuples containing the image identifier and task
    """
    logger.info(f"Starting image generation for Chapter {current_chapter_number}")
    image_tasks = []

    image_service = get_image_service()
    llm_context = _image_llm_context(state, current_chapter_number)

    try:
        # Prefer the numbered AdventureState chapter. The explicit content is
        # needed only by callers that intentionally start work before append.
        state_chapter = next(
            (
                chapter
                for chapter in reversed(state.chapters)
                if chapter.chapter_number == current_chapter_number
            ),
            None,
        )
        if state_chapter is not None:
            current_content = state_chapter.content
        elif chapter_content is not None:
            current_content = chapter_content.content
        else:
            # Special case for first chapter - use story metadata
            if current_chapter_number == 1:
                # Create a scene description from story metadata
                story_category = getattr(state, "storyCategory", "")
                scene_description = f"Adventure beginning in a wondrous {story_category} setting with colorful characters and magical elements"

                # Get protagonist description
                protagonist_description = getattr(
                    state, "protagonist_description", "A young adventurer"
                )

                # Get agency details (empty for first chapter)
                agency_details = {}

                # Get story visual sensory detail
                story_visual_sensory_detail = state.selected_sensory_details.get(
                    "visuals", ""
                )

                # Get character visuals if available
                character_visuals = getattr(state, "character_visuals", {})

                prompt = await image_service.synthesize_image_prompt(
                    scene_description,
                    protagonist_description,
                    agency_details,
                    story_visual_sensory_detail,
                    character_visuals,
                    context=llm_context,
                )

                # DEBUG: Log the prompt value just before creating the task
                logger.debug(
                    f"DEBUG: Value of 'prompt' being passed to generate_image_async: {prompt}"
                )

                # Create the image generation task
                image_tasks.append(
                    (
                        "chapter",
                        asyncio.create_task(
                            image_service.generate_image_async(
                                prompt, context=llm_context
                            )
                        ),
                    )
                )
                return image_tasks

            # For other chapters with no content, we need content to generate an image
            logger.error("No chapters available for image generation")
            return image_tasks

        if not current_content or len(current_content.strip()) == 0:
            logger.error("Chapter has no content, cannot generate image")
            return image_tasks

    except Exception:
        logger.exception("Error generating chapter image")
        return []

    async def render() -> str | None:
        try:
            character_visuals = getattr(state, "character_visuals", {})

            # Prefer inline image_scene emitted during structured chapter generation
            # to eliminate the separate sequential LLM round-trip.
            inline_image_scene = None
            if chapter_content is not None and getattr(
                chapter_content, "image_scene", None
            ):
                inline_image_scene = chapter_content.image_scene.strip()
            elif (
                state_chapter is not None
                and getattr(state_chapter.chapter_content, "image_scene", None)
            ):
                inline_image_scene = state_chapter.chapter_content.image_scene.strip()

            if inline_image_scene and len(inline_image_scene) >= 5:
                image_scene = inline_image_scene
                logger.info(
                    "Using inline image_scene for chapter %s (skipping generate_image_scene LLM call)",
                    current_chapter_number,
                )
            else:
                image_scene = await chapter_manager.generate_image_scene(
                    current_content,
                    character_visuals,
                    context=llm_context,
                )
            logger.info(f"\n=== IMAGE SCENE FOR CHAPTER {current_chapter_number} ===")
            logger.debug(image_scene)
            logger.info("=======================================\n")

            protagonist_description = getattr(
                state, "protagonist_description", "A young adventurer"
            )
            logger.debug(f"Protagonist description: {protagonist_description}")

            agency_details = state.metadata.get("agency", {})

            story_visual_sensory_detail = state.selected_sensory_details.get(
                "visuals", ""
            )

            logger.info(
                f"\n=== CHARACTER VISUALS FOR CHAPTER {current_chapter_number} IMAGE ==="
            )
            if character_visuals and len(character_visuals) > 0:
                for char_name, description in sorted(character_visuals.items()):
                    logger.debug(f"- {char_name}: {description}")
            else:
                logger.info("- No character visuals available")
            logger.info("==============================================\n")

            # If Chapter 1 is lacking character visuals, attempt to extract them from the chapter content
            if current_chapter_number == 1 and not character_visuals:
                # Import the function dynamically to avoid circular imports
                from app.services.websocket.choice_processor import (
                    diagnose_character_visuals,
                )

                try:
                    # Use the diagnostic function to extract character visuals
                    extracted_visuals = await diagnose_character_visuals(
                        current_content,
                        {},
                        context=llm_context,
                    )

                    if extracted_visuals:
                        logger.info(
                            f"Extracted {len(extracted_visuals)} character visuals from Chapter 1"
                        )
                        character_visuals = extracted_visuals

                        # Update the state directly for future use
                        state.character_visuals = extracted_visuals

                        # Log the newly extracted visuals
                        logger.info(
                            "\n=== NEWLY EXTRACTED CHARACTER VISUALS FOR CHAPTER 1 ==="
                        )
                        for char_name, description in sorted(extracted_visuals.items()):
                            logger.debug(f"- {char_name}: {description}")
                        logger.info(
                            "=================================================\n"
                        )
                except Exception as extraction_error:
                    logger.error(
                        f"Error extracting character visuals: {extraction_error}"
                    )

            # Prefer locked character-sheet reference for ch>=2; skip synthesis LLM.
            reference_image = None
            if current_chapter_number >= 2:
                sheet = await await_character_sheet(
                    state, image_service=image_service
                )
                if sheet is not None:
                    reference_image = sheet.to_reference_image()

            if reference_image is not None:
                prompt = build_chapter_prompt_with_sheet(
                    image_scene_description=image_scene,
                    story_visual_sensory_detail=story_visual_sensory_detail,
                )
                logger.info(
                    "Using character_sheet reference for chapter %s (skipping synthesis)",
                    current_chapter_number,
                )
            else:
                # Text-only path: keep synthesis + AGENCY_ visuals as fallback
                prompt = await image_service.synthesize_image_prompt(
                    image_scene,
                    protagonist_description,
                    agency_details,
                    story_visual_sensory_detail,
                    character_visuals,
                    context=llm_context,
                )

        except Exception as scene_error:
            logger.error(f"Error generating image scene: {str(scene_error)}")
            # Extract a short preview of the chapter content as a fallback
            content_preview = current_content[:150].replace("\n", " ").strip()
            image_scene = f"A scene from the story showing {content_preview}..."

            # Get protagonist description
            protagonist_description = getattr(
                state, "protagonist_description", "A young adventurer"
            )

            # Get agency details
            agency_details = state.metadata.get("agency", {})

            # Get story visual sensory detail
            story_visual_sensory_detail = state.selected_sensory_details.get(
                "visuals", ""
            )

            # Get character visuals if available
            character_visuals = getattr(state, "character_visuals", {})

            reference_image = None
            if current_chapter_number >= 2:
                # A scene failure can precede the portrait join. Reuse an
                # in-flight portrait without starting a second request.
                if state._character_sheet_task is not None:
                    sheet = await await_character_sheet(state, image_service=image_service)
                else:
                    sheet = await asyncio.to_thread(get_character_sheet, state)
                if sheet is not None:
                    reference_image = sheet.to_reference_image()

            if reference_image is not None:
                prompt = build_chapter_prompt_with_sheet(
                    image_scene_description=image_scene,
                    story_visual_sensory_detail=story_visual_sensory_detail,
                )
            else:
                prompt = await image_service.synthesize_image_prompt(
                    image_scene,
                    protagonist_description,
                    agency_details,
                    story_visual_sensory_detail,
                    character_visuals,
                    context=llm_context,
                )

            logger.info("Using fallback image generation with scene summary")

        return await image_service.generate_image_async(
            prompt, context=llm_context, reference_image=reference_image
        )

    # Keep scene generation and the portrait wait inside the image deadline.
    task = asyncio.create_task(render())
    portrait = state._character_sheet_task
    if portrait is not None and not portrait.done():
        # Disconnect can happen before render even reaches await_character_sheet.
        def cancel_portrait_if_interrupted(done: asyncio.Task) -> None:
            if done.cancelled() and state._character_sheet_task is portrait:
                portrait.cancel()
                state._character_sheet_task = None

        task.add_done_callback(cancel_portrait_if_interrupted)
    return [("chapter", task)]


async def send_json_locked(
    websocket: Any,
    payload: Dict[str, Any],
    send_lock: Optional[asyncio.Lock] = None,
) -> None:
    if send_lock is not None:
        async with send_lock:
            await websocket.send_json(payload)
    else:
        await websocket.send_json(payload)


async def process_image_tasks(
    image_tasks: List[Tuple[Any, asyncio.Task]],
    current_chapter_number: int,
    websocket: Any,
    *,
    send_lock: Optional[asyncio.Lock] = None,
) -> None:
    """Process completed image generation tasks in completion order."""
    if not image_tasks:
        logger.warning(
            f"No image tasks to process for chapter {current_chapter_number}"
        )
        return

    logger.info(
        f"Chapter {current_chapter_number}: Waiting for {len(image_tasks)} image generation tasks to complete"
    )

    try:
        await _deliver_image_tasks(image_tasks, current_chapter_number, websocket, send_lock)
    finally:
        # asyncio.wait leaves its children running on timeout or cancellation.
        cancel_pending_image_tasks(image_tasks)


async def _deliver_image_tasks(
    image_tasks: list[tuple[Any, asyncio.Task]],
    current_chapter_number: int,
    websocket: Any,
    send_lock: asyncio.Lock | None,
) -> None:
    timeout_seconds = 30
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds
    pending: Dict[asyncio.Task, Any] = {
        task: identifier for identifier, task in image_tasks
    }

    while pending:
        remaining = deadline - loop.time()
        done = set()
        if remaining > 0:
            done, _ = await asyncio.wait(
                pending.keys(),
                timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED,
            )
        if not done:
            for identifier in pending.values():
                logger.error(
                    f"Image generation for {identifier} timed out after {timeout_seconds} seconds"
                )
            return

        for task in done:
            identifier = pending.pop(task)
            try:
                try:
                    image_data = task.result()
                except asyncio.CancelledError:
                    logger.info(
                        f"Image generation task for {identifier} was cancelled"
                    )
                    continue

                if not image_data:
                    logger.warning(f"No image data generated for {identifier}")
                    continue

                if isinstance(identifier, int):
                    await send_json_locked(
                        websocket,
                        {
                            "type": "choice_image_update",
                            "choice_index": identifier,
                            "image_data": image_data,
                        },
                        send_lock=send_lock,
                    )
                    logger.info(f"Sent image update for choice {identifier + 1}")
                elif identifier == "chapter":
                    await send_json_locked(
                        websocket,
                        {
                            "type": "chapter_image_update",
                            "chapter_number": current_chapter_number,
                            "image_data": image_data,
                        },
                        send_lock=send_lock,
                    )
                    logger.info(f"Sent image update for chapter {current_chapter_number}")

            except WebSocketDisconnect:
                logger.info(
                    "WebSocket disconnected before image update could be sent; "
                    f"skipping remaining image updates for chapter {current_chapter_number}"
                )
                return
            except RuntimeError as e:
                if 'Cannot call "send" once a close message has been sent' in str(e):
                    logger.info(
                        "WebSocket was already closed before image update could be sent; "
                        f"skipping remaining image updates for chapter {current_chapter_number}"
                    )
                    return
                logger.exception("Error processing image task for %s", identifier)
            except Exception:
                logger.exception("Error processing image task for %s", identifier)
