import asyncio
import base64
import threading
from collections.abc import AsyncIterator
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PIL import Image

from app.services import image_generation_service
from app.services.character_sheet import ensure_character_sheet, get_character_sheet
from app.services.image_generation_service import ImageGenerationService
from app.services.llm.factory import LLMServiceFactory


def _response(data):
    part = SimpleNamespace(inline_data=SimpleNamespace(data=data))
    candidate = SimpleNamespace(content=SimpleNamespace(parts=[part]))
    return SimpleNamespace(candidates=[candidate])


@pytest.fixture
def image_service(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    client = MagicMock()
    monkeypatch.setattr(
        image_generation_service.genai, "Client", lambda api_key: client
    )
    return ImageGenerationService()


class _FakeGeminiService:
    model = "test-model"

    async def generate_with_prompt(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict[str, object] | None = None,
    ) -> AsyncIterator[str]:
        del system_prompt, user_prompt, context
        yield "A detailed synthesized image prompt."


@pytest.mark.asyncio
async def test_generate_image_uses_nano_banana_2_at_1k(
    image_service,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(source, format="PNG")
    generate_content = image_service.client.models.generate_content
    generate_content.return_value = _response(source.getvalue())

    with caplog.at_level("INFO", logger="story_app"):
        result = await image_service.generate_image_async(
            "A clockwork city",
            retries=0,
            context={
                "adventure_id": "adventure-123",
                "chapter_number": 2,
                "chapter_type": "reflect",
            },
        )

    assert result is not None
    with Image.open(BytesIO(base64.b64decode(result))) as generated:
        assert generated.format == "JPEG"

    call = generate_content.call_args
    assert call.kwargs["model"] == "gemini-3.1-flash-image"
    assert call.kwargs["contents"] == "A clockwork city"
    assert call.kwargs["config"].response_modalities == ["IMAGE"]
    assert call.kwargs["config"].image_config.aspect_ratio == "1:1"
    assert call.kwargs["config"].image_config.image_size == "1K"
    request_record = next(
        record for record in caplog.records if record.message == "Gemini image request"
    )
    response_record = next(
        record for record in caplog.records if record.message == "Gemini image response"
    )
    assert request_record.llm_call_id == response_record.llm_call_id
    assert response_record.adventure_id == "adventure-123"
    assert response_record.chapter_number == 2


@pytest.mark.asyncio
async def test_image_prompt_synthesis_consumes_provider_generator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_llm = _FakeGeminiService()

    def create_for_use_case(
        _cls: type[LLMServiceFactory], _use_case: str
    ) -> _FakeGeminiService:
        return fake_llm

    monkeypatch.setattr(
        LLMServiceFactory,
        "create_for_use_case",
        classmethod(create_for_use_case),
    )

    service = ImageGenerationService.__new__(ImageGenerationService)
    generate_content = MagicMock()
    service.client = SimpleNamespace(
        models=SimpleNamespace(generate_content=generate_content)
    )

    result = await service.synthesize_image_prompt(
        image_scene_description="A bridge above glowing water",
        protagonist_description="A child in a red coat",
        agency_details={},
        story_visual_sensory_detail="blue moonlight",
    )

    assert result == "A detailed synthesized image prompt."
    generate_content.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("visuals", [{}, {"Mina": "a silver cloak"}])
async def test_synthesis_supplies_base_appearance_and_recent_visuals(
    monkeypatch, visuals
):
    prompts = []

    async def generate_with_prompt(*, user_prompt, **kwargs):
        prompts.append(user_prompt)
        yield "Mina crosses a bridge."

    llm = SimpleNamespace(generate_with_prompt=generate_with_prompt)
    monkeypatch.setattr(LLMServiceFactory, "create_for_use_case", lambda use_case: llm)
    service = ImageGenerationService.__new__(ImageGenerationService)
    result = await service.synthesize_image_prompt(
        "Mina crosses a bridge", "a red scarf", {}, "moonlight", visuals
    )
    assert result == "Mina crosses a bridge."
    assert "a red scarf" in prompts[0]
    if visuals:
        assert "Mina: a silver cloak" in prompts[0]
        assert "Prioritize the recent visual descriptions" in prompts[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("response", ["short", RuntimeError("unavailable")])
async def test_synthesis_fallback_keeps_all_scene_details(monkeypatch, response):
    async def generate_with_prompt(**kwargs):
        if isinstance(response, Exception):
            raise response
        yield response

    llm = SimpleNamespace(generate_with_prompt=generate_with_prompt)
    monkeypatch.setattr(LLMServiceFactory, "create_for_use_case", lambda use_case: llm)
    service = ImageGenerationService.__new__(ImageGenerationService)
    result = await service.synthesize_image_prompt(
        "bridge", "red scarf", {"visual_details": "brass key"}, "moonlight"
    )
    assert result == (
        "Colorful storybook illustration of this scene: bridge. "
        "Protagonist: red scarf. Agency: brass key. Atmosphere: moonlight."
    )


@pytest.mark.asyncio
async def test_invalid_provider_bytes_never_become_a_character_sheet(image_service):
    image_service.client.models.generate_content.return_value = _response(b"bad image")
    state = SimpleNamespace(metadata={})
    sheet = await ensure_character_sheet(state, image_service=image_service)
    assert sheet is None
    assert "character_sheet" not in state.metadata
    assert get_character_sheet(state) is None
    assert await image_service.generate_image_async("scene", retries=0) is None


@pytest.mark.asyncio
async def test_png_provider_image_becomes_a_usable_jpeg_reference(image_service):
    source = BytesIO()
    Image.new("RGBA", (8, 8), "blue").save(source, format="PNG")
    provider = image_service.client.models.generate_content
    provider.return_value = _response(source.getvalue())
    state = SimpleNamespace(metadata={})
    sheet = await ensure_character_sheet(state, image_service=image_service)
    saved = get_character_sheet(state)
    assert saved is not None
    assert saved == sheet
    with Image.open(BytesIO(saved.to_reference_image().jpeg_bytes)) as jpeg:
        jpeg.load()
        assert jpeg.format == "JPEG"
        assert jpeg.size == (8, 8)
    assert await ensure_character_sheet(state, image_service=image_service) == sheet
    provider.assert_called_once()


@pytest.mark.parametrize("error", [None, RuntimeError("provider unavailable")])
def test_cancelling_during_backoff_stops_further_requests(
    monkeypatch, image_service, error
):
    provider = image_service.client.models.generate_content
    provider.return_value = SimpleNamespace(candidates=[])
    provider.side_effect = error
    waits = []
    release = threading.Event()

    async def cancel_on_backoff():
        loop = asyncio.get_running_loop()
        backing_off = asyncio.Event()

        def blocking_sleep(delay):
            waits.append(delay)
            loop.call_soon_threadsafe(backing_off.set)
            release.wait(timeout=5)

        async def async_sleep(delay):
            waits.append(delay)
            backing_off.set()
            await asyncio.Event().wait()

        # Gate either kind of delay so a worker cannot run ahead of cancellation.
        monkeypatch.setattr("time.sleep", blocking_sleep)
        monkeypatch.setattr(asyncio, "sleep", async_sleep)
        task = asyncio.create_task(image_service.generate_image_async("scene"))
        try:
            await asyncio.wait_for(backing_off.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    # asyncio.run joins executor threads, including any surviving cancellation.
    asyncio.run(cancel_on_backoff())
    assert (provider.call_count, waits) == (1, [2])


@pytest.mark.asyncio
@pytest.mark.parametrize("succeeds", [True, False])
async def test_image_retry_limit_and_recovery(monkeypatch, image_service, succeeds):
    provider = image_service.client.models.generate_content
    source = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(source, format="PNG")
    missing = SimpleNamespace(candidates=[])
    provider.side_effect = [
        RuntimeError("unavailable"),
        missing,
        _response(source.getvalue()) if succeeds else missing,
    ]
    waits = []

    async def async_sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", async_sleep)
    result = await image_service.generate_image_async("scene", retries=2)
    assert bool(result) == succeeds
    assert provider.call_count == 3
    assert waits == [2, 4]


def test_timeout_during_provider_call_allows_finish_without_retry(
    monkeypatch, image_service
):
    provider = image_service.client.models.generate_content
    released = threading.Event()
    monkeypatch.setattr("time.sleep", lambda delay: None)

    async def expire_in_flight():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()

        def generate(**kwargs):
            loop.call_soon_threadsafe(started.set)
            released.wait(timeout=5)
            return SimpleNamespace(candidates=[])

        provider.side_effect = generate
        task = asyncio.create_task(image_service.generate_image_async("scene"))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(task, timeout=0)
        finally:
            released.set()

    asyncio.run(expire_in_flight())
    provider.assert_called_once()
