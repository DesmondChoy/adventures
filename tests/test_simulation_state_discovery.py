"""Exercise state discovery without generating prose or starting the preview server."""

import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from tests.simulations import generate_chapter_summaries as summaries


@pytest.fixture(autouse=True)
def isolated_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def save_state(suffix):
    path = Path("logs/simulations") / f"simulation_state_{suffix}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    return str(path)


@pytest.mark.parametrize("older_file", [False, True])
def test_discovers_real_writer_output(monkeypatch, older_file):
    from tests.simulations import generate_all_chapters as writer

    clock = Mock()
    clock.now.return_value = datetime(2026, 4, 14, 13, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(writer, "datetime", clock)
    state = writer.SimulationState(
        current_chapter_id="start",
        selected_narrative_elements={"settings": "forest"},
        selected_sensory_details={
            "visuals": "trees",
            "sounds": "birds",
            "smells": "pine",
        },
        selected_theme="kindness",
        selected_moral_teaching="help others",
        selected_plot_twist="a secret",
    )
    saved = state.save_to_file()
    if older_file:
        save_state("2026-04-14_13-29-59_older")

    assert summaries.find_latest_simulation_state() == saved


@pytest.mark.parametrize("reverse", [False, True])
def test_seconds_and_filename_break_ties(monkeypatch, reverse):
    latest = save_state("2026-04-14_13-30-01_b")
    save_state("2026-04-14_13-30-01_a")
    save_state("2026-04-14_13:30_c")
    save_state("2026-04-13_23-59-59_d")
    paths = sorted(Path("logs/simulations").iterdir(), reverse=reverse)
    monkeypatch.setattr(Path, "glob", Mock(return_value=paths))
    assert summaries.find_latest_simulation_state() == latest


def test_missing_or_malformed_states():
    assert summaries.find_latest_simulation_state() is None
    save_state("bad")
    save_state("2026-02-30_13:30_run")
    save_state("2026-04-14_25-00-00_run")
    save_state("2026-04-14_13-30-00_")
    Path("logs/simulations/simulation_state_2026-04-14_13-31-00_dir.json").mkdir()
    assert summaries.find_latest_simulation_state() is None


@pytest.mark.parametrize("explicit", [False, True])
def test_summary_cli_selects_state(monkeypatch, explicit):
    saved = save_state("2026-04-14_13:30_run")
    Path("custom.json").write_text("{}")
    args = ["custom.json"] if explicit else []
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(sys, "argv", [summaries.__file__, *args, "--react-json"])
    result = runpy.run_path(summaries.__file__, run_name="__main__")
    assert result["state_file"] == ("custom.json" if explicit else saved)


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [False, True])
async def test_preview_selects_state(monkeypatch, explicit):
    from tests import summary_chapter_preview as preview

    saved = save_state("2026-04-14_13:30_run")
    generate = AsyncMock(return_value={"chapterSummaries": []})
    monkeypatch.setattr(preview, "generate_summary_data", generate)
    monkeypatch.setattr(preview, "summary_data", {})
    monkeypatch.setattr(preview.webbrowser, "open", Mock())
    monkeypatch.setattr(preview.uvicorn, "Config", Mock())
    monkeypatch.setattr(preview.uvicorn, "Server", Mock(return_value=AsyncMock()))
    await preview.main("custom.json" if explicit else None)
    generate.assert_awaited_once_with("custom.json" if explicit else saved)
