"""Exercise the analysis wrapper's server lifecycle without opening a socket."""

import subprocess
import sys
import time
from unittest.mock import Mock, call

import pytest

from tests.simulations import run_test_analysis as analysis


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_server_progresses_after_heavy_logging(stream, tmp_path, monkeypatch, capfd, request):
    # Keep the launcher's stream handling, replacing only the uvicorn command.
    popen = subprocess.Popen
    marker = tmp_path / "progress"
    script = """
import sys, time
from pathlib import Path
stream = getattr(sys, sys.argv[1])
stream.write("x" * (2 * 1024 * 1024))
stream.flush()
Path(sys.argv[2]).touch()
time.sleep(60)
"""

    def launch(cmd, **kwargs):
        process = popen([sys.executable, "-c", script, stream, marker], **kwargs)

        def reap_if_needed():
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

        request.addfinalizer(reap_if_needed)
        return process

    monkeypatch.setattr(analysis, "check_port_available", lambda port: True)
    monkeypatch.setattr(analysis, "wait_for_server", lambda *args, **kwargs: True)
    monkeypatch.setattr(analysis.subprocess, "Popen", launch)

    with analysis.ServerManager() as server:
        child = server.process
        deadline = time.monotonic() + 5
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists(), f"child stalled writing {stream}"
        assert child.poll() is None

    assert child.returncode is not None
    assert server.process is None
    out, err = capfd.readouterr()
    assert ("x" * 1024) in (out if stream == "stdout" else err)


def test_existing_server_is_left_running(monkeypatch):
    launch = Mock()
    monkeypatch.setattr(analysis, "check_port_available", lambda port: False)
    monkeypatch.setattr(analysis.subprocess, "Popen", launch)
    with analysis.ServerManager() as server:
        assert server.process is None
    launch.assert_not_called()


@pytest.mark.parametrize("error", [None, OSError("readiness check failed")])
def test_failed_start_reaps_server(monkeypatch, error):
    child = Mock()
    monkeypatch.setattr(analysis, "check_port_available", lambda port: True)
    monkeypatch.setattr(analysis.subprocess, "Popen", Mock(return_value=child))
    monkeypatch.setattr(analysis, "wait_for_server", Mock(return_value=False, side_effect=error))
    server = analysis.ServerManager()
    assert server.start_server() is False
    assert child.method_calls == [call.terminate(), call.wait(timeout=10)]
    assert server.process is None


def test_unresponsive_server_is_killed_and_reaped():
    server = analysis.ServerManager()
    child = server.process = Mock()
    child.wait.side_effect = [subprocess.TimeoutExpired("server", 10), 0]
    server.stop_server()
    assert child.method_calls == [
        call.terminate(), call.wait(timeout=10), call.kill(), call.wait(timeout=5)
    ]
    assert server.process is None
