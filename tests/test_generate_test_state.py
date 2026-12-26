"""Exercise the test state utility without running a live adventure."""

import json
import subprocess
import sys
from unittest.mock import AsyncMock, Mock

import pytest

from tests.utils import generate_test_state as utility


@pytest.fixture
def simulate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from tests.simulations import generate_all_chapters as generator

    simulate = AsyncMock(
        return_value=generator.SimulationState(
            current_chapter_id="start",
            metadata={"simulation": {"choices": ("left", "right")}},
        )
    )
    monkeypatch.setattr(generator, "generate_all_chapters", simulate)
    return simulate


@pytest.mark.parametrize(
    "source",
    [
        "realistic:generate_all_chapters",
        "mock:fallback",
        "mock:error_fallback",
        "mock:hardcoded",
    ],
)
async def test_saves_returned_state_once(tmp_path, monkeypatch, simulate, source):
    if source == "mock:fallback":
        simulate.return_value = None
    elif source == "mock:error_fallback":
        simulate.side_effect = ConnectionError("offline")

    output = tmp_path / "nested" / "state.json"
    save = Mock(wraps=utility._save_state)
    monkeypatch.setattr(utility, "_save_state", save)
    use_mock = source == "mock:hardcoded"
    state = await utility.generate_test_state(
        "clockwork_sky_city", "Astronomy", output_file=str(output), use_mock=use_mock
    )

    assert json.loads(output.read_text()) == state
    save.assert_called_once_with(state, str(output))
    if use_mock:
        simulate.assert_not_awaited()
    else:
        simulate.assert_awaited_once_with("clockwork_sky_city", "Astronomy")

    metadata = state["metadata"]["simulation"]
    assert metadata["state_source"] == source
    assert metadata["generation_timestamp"]
    if source.startswith("mock:"):
        assert metadata["is_mock"]
        assert metadata["story_category"] == "clockwork_sky_city"
        assert metadata["lesson_topic"] == "Astronomy"
    else:
        assert metadata["choices"] == ["left", "right"]
    if source == "mock:error_fallback":
        assert metadata["error"] == "offline"


async def test_save_error_propagates_after_success(tmp_path, monkeypatch, simulate):
    save = Mock(side_effect=PermissionError("read only"))
    monkeypatch.setattr(utility, "_save_state", save)
    with pytest.raises(PermissionError, match="read only"):
        await utility.generate_test_state(output_file=str(tmp_path / "state.json"))
    save.assert_called_once()
    assert save.call_args.args[0]["current_chapter_id"] == "start"


def test_cli_fails_when_output_is_a_directory(tmp_path):
    result = subprocess.run(
        [sys.executable, utility.__file__, "--mock", "--output", str(tmp_path)],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert "IsADirectoryError" in result.stderr
