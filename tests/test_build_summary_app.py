"""Exercise the summary builder using temporary checkouts and a fake npm."""

import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from tools import build_summary_app as builder

SERVED = Path("app/static/summary-chapter")


def write_build(source: Path) -> None:
    dist = source / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "assets/index-new.js").write_text("bundle")
    (dist / "assets/index-new.css").write_text("styles")
    (dist / "index.html").write_text(
        '<script type="module" crossorigin src="/adventure/assets/index-new.js"></script>'
        '<link rel="stylesheet" crossorigin href="/adventure/assets/index-new.css">'
    )


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / SERVED
    monkeypatch.setattr(builder, "SUMMARY_DIR", source, raising=False)
    source.mkdir(parents=True)
    (source / "package.json").write_text("{}")
    (source / "index.html").write_text("source")
    (source / "summary-state-handler.js").write_text("state")
    (source / "react-app-patch.js").write_text("buttons")
    return source


@pytest.fixture
def npm(checkout, monkeypatch, tmp_path):
    def run(command, *, cwd=None, **kwargs):
        if command[:3] == ["npm", "run", "build"]:
            assert Path(cwd).resolve().is_relative_to(tmp_path.resolve())
            write_build(Path(cwd))
        return subprocess.CompletedProcess(command, 0, stdout="v1")

    npm = Mock(side_effect=run)
    monkeypatch.setattr(subprocess, "run", npm)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["build_summary_app.py", "--skip-install"])
    return npm


def test_default_production_build_keeps_checkout_and_dist(checkout, npm):
    status = builder.main()

    assert (checkout / "package.json").is_file()
    assert (checkout / "index.html").read_text() == "source"
    assert (checkout / "summary-state-handler.js").read_text() == "state"
    assert (checkout / "react-app-patch.js").read_text() == "buttons"
    assert (checkout / "dist/assets/index-new.js").read_text() == "bundle"
    assert status == 0


@pytest.mark.parametrize("unsafe", ["missing-package", "linked-dist", "parent"])
def test_cli_refuses_unsafe_paths_before_running_npm(checkout, npm, tmp_path, unsafe):
    if unsafe == "missing-package":
        (checkout / "package.json").unlink()
    elif unsafe == "linked-dist":
        (tmp_path / "other").mkdir()
        (checkout / "dist").symlink_to(tmp_path / "other", target_is_directory=True)
    else:
        sys.argv.extend(["--output-dir", str(checkout.parent)])

    assert builder.main() == 1
    npm.assert_not_called()
    assert (checkout / "index.html").read_text() == "source"


@pytest.mark.parametrize(
    "target",
    [
        "summary-chapter",
        "alias/../summary-chapter",
        ".",
        "summary-chapter/nested",
        "summary-chapter/dist",
        "alias/nested",
        "SUMMARY-CHAPTER/nested",
    ],
)
def test_copy_rejects_overlapping_paths(checkout, target):
    write_build(checkout)
    (checkout.parent / "alias").symlink_to(checkout, target_is_directory=True)
    # On case-sensitive filesystems, create an alias for the same directory.
    alternate_case = checkout.parent / "SUMMARY-CHAPTER"
    if not alternate_case.exists():
        alternate_case.symlink_to(checkout, target_is_directory=True)
    destination = checkout.parent / target

    result = builder.copy_build_output(checkout, destination, max_retries=1)

    assert (checkout / "package.json").is_file()
    assert (checkout / "dist/assets/index-new.js").is_file()
    assert not (checkout / "nested").exists()
    assert result is False


def test_copy_rejects_output_symlink_to_another_directory(checkout, tmp_path):
    write_build(checkout)
    other = tmp_path / "other"
    other.mkdir()
    destination = tmp_path / "output"
    destination.symlink_to(other, target_is_directory=True)

    assert builder.copy_build_output(checkout, destination, max_retries=1) is False
    assert not (other / "index.html").exists()


def test_copy_rejects_nested_output_symlink(checkout, tmp_path):
    write_build(checkout)
    destination = tmp_path / "output"
    destination.mkdir()
    (destination / "assets").symlink_to(checkout, target_is_directory=True)

    assert builder.copy_build_output(checkout, destination, max_retries=1) is False
    assert not (checkout / "index-new.js").exists()
    assert (destination / "assets").is_symlink()


def test_failed_copy_returns_failure_and_keeps_old_page(
    checkout, tmp_path, monkeypatch
):
    write_build(checkout)
    destination = tmp_path / "output"
    destination.mkdir()
    (destination / "index.html").write_text("previous")
    monkeypatch.setattr(builder.shutil, "copy2", Mock(side_effect=PermissionError))

    assert builder.copy_build_output(checkout, destination, max_retries=1) is False
    assert (destination / "index.html").read_text() == "previous"


def test_custom_destination_receives_build_and_keeps_existing_files(checkout, tmp_path):
    write_build(checkout)
    destination = tmp_path / "output"
    destination.mkdir()
    (destination / "notes.txt").write_text("keep")

    assert builder.copy_build_output(checkout, destination)
    assert (destination / "notes.txt").read_text() == "keep"
    assert (destination / "assets/index-new.js").read_text() == "bundle"
    assert (destination / "index.html").read_bytes() == (
        checkout / "dist/index.html"
    ).read_bytes()


def test_build_from_separate_checkout_updates_served_assets_and_keeps_scripts(
    checkout, tmp_path, npm
):
    source = tmp_path / "react"
    source.mkdir()
    (source / "package.json").write_text("{}")
    (checkout / "package.json").unlink()
    shell = (
        '<meta name="robots" content="noindex">'
        '<script src="/adventure/summary-state-handler.js?v=1"></script>'
        '<script type="module" crossorigin src="/adventure/assets/index-old.js"></script>'
        '<link rel="stylesheet" crossorigin href="/adventure/assets/index-old.css">'
        '<script src="/adventure/react-app-patch.js?v=2"></script>'
    )
    (checkout / "index.html").write_text(shell)
    sys.argv.extend(["--source-dir", str(source), "--output-dir", str(SERVED)])

    assert builder.main() == 0
    assert (checkout / "index.html").read_text() == shell.replace(
        "index-old", "index-new"
    )
    assert (checkout / "assets/index-new.js").read_text() == "bundle"
    assert (checkout / "assets/index-new.css").read_text() == "styles"
    assert (checkout / "summary-state-handler.js").read_text() == "state"
    assert (checkout / "react-app-patch.js").read_text() == "buttons"
    assert (source / "dist/index.html").is_file()
