"""Locked protagonist+agency character sheet for chapter image consistency.

Stored in state.metadata["character_sheet"] as JPEG base64 so resume needs no
schema migration. Parsed at this boundary before Gemini sees any bytes.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Dict, Literal, Optional, TypedDict

from PIL import Image

logger = logging.getLogger("story_app")

CHARACTER_SHEET_MIME: Literal["image/jpeg"] = "image/jpeg"


class CharacterSheetDict(TypedDict):
    jpeg_b64: str
    mime: Literal["image/jpeg"]
    locked_chapter: int
    agency_name: str
    visual_summary: str


@dataclass(frozen=True)
class ReferenceImage:
    """Bytes Gemini can condition on. No adventure/metadata knowledge."""

    jpeg_bytes: bytes
    mime: Literal["image/jpeg"] = CHARACTER_SHEET_MIME


@dataclass(frozen=True)
class CharacterSheet:
    """Locked protagonist+agency reference for ch>=2 image gen."""

    jpeg_bytes: bytes
    mime: Literal["image/jpeg"]
    locked_chapter: int
    agency_name: str
    visual_summary: str

    def to_reference_image(self) -> ReferenceImage:
        return ReferenceImage(jpeg_bytes=self.jpeg_bytes, mime=self.mime)

    def to_metadata_dict(self) -> CharacterSheetDict:
        return {
            "jpeg_b64": base64.b64encode(self.jpeg_bytes).decode("ascii"),
            "mime": self.mime,
            "locked_chapter": self.locked_chapter,
            "agency_name": self.agency_name,
            "visual_summary": self.visual_summary,
        }

    @classmethod
    def from_metadata_dict(cls, raw: Dict[str, Any]) -> "CharacterSheet":
        if not isinstance(raw, dict):
            raise ValueError("character_sheet metadata must be a dict")
        jpeg_b64 = raw.get("jpeg_b64")
        if not isinstance(jpeg_b64, str) or not jpeg_b64.strip():
            raise ValueError("character_sheet missing jpeg_b64")
        try:
            jpeg_bytes = base64.b64decode(jpeg_b64, validate=True)
            with Image.open(BytesIO(jpeg_bytes), formats=["JPEG"]) as image:
                image.load()
        except Exception as exc:
            raise ValueError("character_sheet requires a decodable base64 JPEG") from exc
        mime = raw.get("mime") or CHARACTER_SHEET_MIME
        if mime != CHARACTER_SHEET_MIME:
            raise ValueError(f"unsupported character_sheet mime: {mime}")
        locked_chapter = raw.get("locked_chapter", 1)
        if isinstance(locked_chapter, str):
            locked_chapter = int(locked_chapter)
        if type(locked_chapter) is not int or locked_chapter < 1:
            raise ValueError("character_sheet requires a positive locked_chapter")
        agency_name = str(raw.get("agency_name") or "").strip() or "Unknown Agency"
        visual_summary = str(raw.get("visual_summary") or "").strip()
        return cls(
            jpeg_bytes=jpeg_bytes,
            mime=CHARACTER_SHEET_MIME,
            locked_chapter=locked_chapter,
            agency_name=agency_name,
            visual_summary=visual_summary,
        )


def get_character_sheet(state: Any) -> Optional[CharacterSheet]:
    """Return parsed sheet from state.metadata, or None if missing/invalid."""
    metadata = getattr(state, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    raw = metadata.get("character_sheet")
    if not raw:
        return None
    try:
        return CharacterSheet.from_metadata_dict(raw)
    except ValueError as exc:
        logger.warning("Ignoring corrupt character_sheet metadata: %s", exc)
        return None


def build_character_sheet_prompt(
    *,
    protagonist_description: str,
    agency_name: str,
    agency_category: str,
    agency_visual_details: str,
    story_visual_sensory_detail: str,
) -> str:
    """Neutral-pose character reference sheet prompt (plain background)."""
    protagonist = (protagonist_description or "A young adventurer").strip()
    agency = (agency_name or "their companion").strip()
    category = (agency_category or "").strip()
    visuals = (agency_visual_details or "").strip()
    mood = (story_visual_sensory_detail or "").strip()

    agency_line = agency
    if category:
        agency_line = f"{agency} ({category})"
    if visuals:
        agency_line = f"{agency_line}: {visuals}"

    mood_clause = f" Soft world mood hint: {mood}." if mood else ""

    return (
        "Character reference sheet for a children's storybook, not a story scene. "
        f"Show the protagonist ({protagonist}) together with their agency "
        f"({agency_line}). Neutral standing pose, plain light backdrop, clear face, "
        "outfit, and agency props visible for later consistency. Full or three-quarter "
        f"body, colorful storybook illustration style, square composition.{mood_clause}"
    )


def build_chapter_prompt_with_sheet(
    *,
    image_scene_description: str,
    story_visual_sensory_detail: str = "",
) -> str:
    """Scene prompt when a character-sheet reference image is attached."""
    scene = (image_scene_description or "").strip()
    mood = (story_visual_sensory_detail or "").strip()
    mood_clause = f" Atmosphere: {mood}." if mood else ""
    return (
        "Storybook illustration matching the character in the reference image. "
        "Keep the protagonist and their agency visually consistent with the reference "
        f"(same face, outfit, colors, and agency props). Scene: {scene}.{mood_clause}"
    )


async def ensure_character_sheet(
    state: Any,
    *,
    image_service: Any = None,
) -> Optional[CharacterSheet]:
    """Lock sheet once after ch1 agency pick. Idempotent; fails soft to None."""
    agency = {}
    metadata = getattr(state, "metadata", None)
    if isinstance(metadata, dict):
        if metadata.get("character_sheet"):
            existing = await asyncio.to_thread(get_character_sheet, state)
            if existing is not None:
                return existing
        agency = metadata.get("agency") or {}
    if not isinstance(agency, dict):
        agency = {}

    agency_name = str(agency.get("name") or "").strip() or "Unknown Agency"
    agency_category = str(agency.get("category") or "").strip()
    agency_visual_details = str(agency.get("visual_details") or "").strip()
    protagonist_description = (
        str(getattr(state, "protagonist_description", "") or "").strip()
        or "A young adventurer"
    )
    sensory = getattr(state, "selected_sensory_details", None) or {}
    story_visual = ""
    if isinstance(sensory, dict):
        story_visual = str(sensory.get("visuals") or "").strip()

    visual_summary = "; ".join(
        part
        for part in (
            protagonist_description,
            f"agency={agency_name}",
            agency_visual_details,
        )
        if part
    )

    prompt = build_character_sheet_prompt(
        protagonist_description=protagonist_description,
        agency_name=agency_name,
        agency_category=agency_category,
        agency_visual_details=agency_visual_details,
        story_visual_sensory_detail=story_visual,
    )

    if image_service is None:
        from app.services.websocket.image_generator import get_image_service

        image_service = get_image_service()

    llm_context = {
        "adventure_id": (
            metadata.get("adventure_id") if isinstance(metadata, dict) else None
        ),
        "chapter_number": 1,
        "chapter_type": "story",
    }

    try:
        jpeg_b64 = await image_service.generate_image_async(
            prompt,
            context=llm_context,
        )
    except Exception as exc:
        logger.error("character_sheet generation failed: %s", exc)
        return None

    if not jpeg_b64:
        logger.warning("character_sheet generation returned no image; text-only fallback")
        return None

    try:
        sheet = await asyncio.to_thread(
            CharacterSheet.from_metadata_dict,
            {
                "jpeg_b64": jpeg_b64,
                "agency_name": agency_name,
                "visual_summary": visual_summary,
            },
        )
    except ValueError as exc:
        logger.error("character_sheet decode failed: %s", exc)
        return None

    if not isinstance(getattr(state, "metadata", None), dict):
        state.metadata = {}
    state.metadata["character_sheet"] = sheet.to_metadata_dict()
    logger.info(
        "character_sheet_locked",
        extra={
            "agency_name": agency_name,
            "jpeg_bytes": len(sheet.jpeg_bytes),
            "locked_chapter": 1,
            "adventure_id": llm_context.get("adventure_id"),
        },
    )
    return sheet


def start_character_sheet_task(
    state: Any,
    *,
    image_service: Any = None,
) -> Optional[asyncio.Task]:
    """Start character-sheet generation in the background without blocking chapter gen."""
    if get_character_sheet(state) is not None:
        return None

    existing_task = getattr(state, "_character_sheet_task", None)
    if existing_task is not None and not existing_task.done():
        return existing_task

    task = asyncio.create_task(
        ensure_character_sheet(state, image_service=image_service)
    )
    state._character_sheet_task = task

    def _log_sheet_task_error(done_task: asyncio.Task) -> None:
        if done_task.cancelled():
            return
        exc = done_task.exception()
        if exc is not None:
            logger.error("Background character_sheet task failed: %s", exc)

    task.add_done_callback(_log_sheet_task_error)
    return task


async def await_character_sheet(
    state: Any,
    *,
    image_service: Any = None,
) -> Optional[CharacterSheet]:
    """Return locked character sheet, awaiting any in-flight background task first."""
    pending_task = getattr(state, "_character_sheet_task", None)
    if pending_task is not None:
        try:
            sheet = await pending_task
        except Exception as exc:
            logger.error("Awaiting background character_sheet task failed: %s", exc)
            sheet = None
        finally:
            if getattr(state, "_character_sheet_task", None) is pending_task:
                state._character_sheet_task = None
        if sheet is not None:
            return sheet
        return await asyncio.to_thread(get_character_sheet, state)

    return await ensure_character_sheet(state, image_service=image_service)
