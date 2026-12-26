import asyncio
import base64
import logging
import os
from io import BytesIO
from typing import TYPE_CHECKING, Any, Optional
from uuid import uuid4

from google import genai
from google.genai import types
from PIL import Image

if TYPE_CHECKING:
    from app.services.character_sheet import ReferenceImage

logger = logging.getLogger("story_app")


def _image_log_context(
    context: dict[str, Any] | None,
) -> dict[str, Any]:
    if not context:
        return {}
    return {
        key: context[key]
        for key in (
            "adventure_id",
            "chapter_number",
            "chapter_type",
            "choice_index",
        )
        if context.get(key) is not None
    }


class _MissingImage(Exception):
    """The provider responded without an image. The next attempt may succeed."""


class ImageGenerationService:
    """Service for generating images from text prompts using Gemini."""

    def __init__(self):
        """Initialize Gemini service with the specified model."""
        self.model_name = "gemini-3.1-flash-image"

        api_key = os.getenv("GOOGLE_API_KEY")

        if not api_key:
            logger.warning("GOOGLE_API_KEY is not set in environment variables!")

        self.client = genai.Client(api_key=api_key)

    async def generate_image_async(
        self,
        prompt: str,
        retries: int = 5,
        context: dict[str, Any] | None = None,
        reference_image: Optional["ReferenceImage"] = None,
    ) -> str | None:
        """Generate image asynchronously and return as base64 string.

        Args:
            prompt: Text description of the image to generate
            retries: Number of retry attempts if generation fails
            context: Optional logging context (adventure_id, chapter_number, ...)
            reference_image: Optional character-sheet JPEG for multimodal conditioning

        Returns:
            Base64 encoded JPEG, or None if generation fails
        """
        for attempt in range(retries + 1):
            if attempt:
                delay = 2**attempt
                logger.info("Retrying in %s seconds...", delay)
                await asyncio.sleep(delay)

            log_context = {
                "llm_provider": "gemini",
                "llm_model": self.model_name,
                "llm_use_case": "image_generation",
                "llm_call_id": str(uuid4()),
                "llm_attempt": attempt + 1,
                **_image_log_context(context),
            }
            # Keep retries on the event loop so cancellation stops future requests.
            try:
                return await asyncio.to_thread(
                    self._generate_image, prompt, reference_image, log_context
                )
            except _MissingImage:
                logger.warning(
                    "Gemini image request returned no image", extra=log_context
                )
            except Exception as error:
                logger.exception(
                    "Gemini image request failed",
                    extra={**log_context, "error_type": type(error).__name__},
                )

        logger.error("All %s image generation attempts failed for prompt", retries + 1)
        return None

    def _generate_image(
        self,
        prompt: str,
        reference_image: Optional["ReferenceImage"],
        log_context: dict[str, Any],
    ) -> str | None:
        """Run one blocking Gemini request and image conversion in a worker thread."""
        has_reference = reference_image is not None and bool(reference_image.jpeg_bytes)
        if has_reference:
            contents = [
                prompt,
                types.Part.from_bytes(
                    data=reference_image.jpeg_bytes,
                    mime_type=reference_image.mime,
                ),
            ]
        else:
            contents = prompt

        logger.info(
            "Gemini image request",
            extra={
                **log_context,
                "llm_prompt": prompt,
                "llm_prompt_chars": len(prompt),
                "image_gen_has_reference": has_reference,
                "image_gen_reference_mime": reference_image.mime
                if has_reference
                else None,
            },
        )

        # Generate a square 1K image using Nano Banana 2.
        response = self.client.models.generate_content(
            model=self.model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE"],
                image_config=types.ImageConfig(
                    aspect_ratio="1:1",
                    image_size="1K",
                ),
            ),
        )

        image_bytes = None
        for candidate in response.candidates or []:
            for part in getattr(candidate.content, "parts", None) or []:
                if part.inline_data and part.inline_data.data:
                    image_bytes = part.inline_data.data
                    break
            if image_bytes:
                break

        if not image_bytes:
            raise _MissingImage

        buffered = BytesIO()
        try:
            with Image.open(BytesIO(image_bytes)) as image:
                image.convert("RGB").save(buffered, format="JPEG")
        except Exception:
            logger.exception("Error processing image data", extra=log_context)
            return None

        logger.info(
            "Gemini image response",
            extra={**log_context, "llm_response_bytes": len(image_bytes)},
        )
        return base64.b64encode(buffered.getvalue()).decode("ascii")

    async def synthesize_image_prompt(
        self,
        image_scene_description: str,
        protagonist_description: str,
        agency_details: dict[str, str],
        story_visual_sensory_detail: str,
        character_visuals: dict[str, str] | None = None,
        context: dict[str, Any] | None = None,
    ) -> str:
        """Synthesize a coherent image prompt using LLM to combine multiple inputs.

        This function uses Gemini Flash to intelligently combine the protagonist description,
        agency details, scene description, and sensory details into a coherent, optimized
        prompt for image generation.

        Args:
            image_scene_description: A concise summary of the key visual moment in the chapter
            protagonist_description: The base appearance of the main character
            agency_details: Dictionary containing agency category, name, and visual details
            story_visual_sensory_detail: Overall visual mood element for the story's world
            character_visuals: Dictionary of character names and their visual descriptions

        Returns:
            A synthesized prompt, or a scene description if synthesis fails.
        """
        try:
            from app.services.llm.prompt_templates import IMAGE_SYNTHESIS_PROMPT

            logger.debug(f"Scene Description: {image_scene_description}")
            logger.debug(f"Protagonist Description: {protagonist_description}")
            logger.debug(f"Story Visual Sensory Detail: {story_visual_sensory_detail}")

            if agency_details:
                logger.debug(f"- Category: {agency_details.get('category', 'N/A')}")
                logger.debug(f"- Name: {agency_details.get('name', 'N/A')}")
                logger.debug(
                    f"- Visual Details: {agency_details.get('visual_details', 'N/A')}"
                )
            logger.debug("Character visuals: %s", character_visuals)

            if character_visuals:
                character_visual_context = "Character Visual Descriptions:\n"
                for name, description in character_visuals.items():
                    character_visual_context += f"- {name}: {description}\n"
            else:
                character_visual_context = "No additional character visuals available"

            meta_prompt = IMAGE_SYNTHESIS_PROMPT.format(
                image_scene_description=image_scene_description,
                protagonist_description=protagonist_description,
                agency_category=agency_details.get("category", "N/A"),
                agency_name=agency_details.get("name", "N/A"),
                agency_visual_details=agency_details.get("visual_details", "N/A"),
                story_visual_sensory_detail=story_visual_sensory_detail,
                character_visual_context=character_visual_context,
            )

            from app.services.llm.factory import LLMServiceFactory

            llm = LLMServiceFactory.create_for_use_case("image_prompt_synthesis")

            chunks = []
            response_generator = llm.generate_with_prompt(
                system_prompt="You are a helpful assistant that follows instructions precisely.",
                user_prompt=meta_prompt,
                context={
                    **(context or {}),
                    "skip_paragraph_formatting": True,
                },
            )
            async for chunk in response_generator:
                chunks.append(chunk)
            synthesized_prompt = "".join(chunks).strip()

            if len(synthesized_prompt) >= 10:
                logger.debug("Synthesized image prompt: %s", synthesized_prompt)
                return synthesized_prompt
            logger.warning("Image prompt too short, using fallback")
        except Exception:
            logger.exception("Error synthesizing image prompt")

        fallback_prompt = (
            f"Colorful storybook illustration of this scene: {image_scene_description}. "
            f"Protagonist: {protagonist_description}. "
            f"Agency: {agency_details.get('visual_details', '')}. "
            f"Atmosphere: {story_visual_sensory_detail}."
        )
        logger.debug("Fallback image prompt: %s", fallback_prompt)
        return fallback_prompt
