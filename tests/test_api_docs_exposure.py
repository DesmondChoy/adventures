"""Production hides FastAPI's OpenAPI schema and docs UIs; local keeps them.

Each case imports the real ``app.main`` in a fresh interpreter, because the
production check runs once when the FastAPI app is created.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOC_PATHS = ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc")
ENV_SIGNALS = ("APP_ENVIRONMENT", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME")

PROBE = f"""
import json
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app, base_url="http://localhost")
print(json.dumps({{
    "status": {{path: client.get(path).status_code for path in {DOC_PATHS!r}}},
    "routes": sorted(getattr(route, "path", "") for route in app.routes),
}}))
"""


def _probe_app(**signals: str) -> dict:
    env = {key: value for key, value in os.environ.items() if key not in ENV_SIGNALS}
    # Empty values also stop a developer's .env from supplying these signals.
    env.update({key: "" for key in ENV_SIGNALS})
    env.update(signals)
    env.update(
        {
            "SECRET_KEY": "api-docs-test-secret",
            "SUPABASE_URL": "http://127.0.0.1:54321",
            "SUPABASE_ANON_KEY": "api-docs-test-anon",
            "SUPABASE_SERVICE_KEY": "api-docs-test-service",
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(
    "signals",
    [
        {"APP_ENVIRONMENT": "production"},
        {"APP_ENVIRONMENT": "prod"},
        {"RAILWAY_ENVIRONMENT": "production"},
        {"RAILWAY_ENVIRONMENT_NAME": "production"},
    ],
)
def test_production_hides_openapi_schema_and_docs(signals: dict[str, str]) -> None:
    probe = _probe_app(**signals)

    assert probe["status"] == {path: 404 for path in DOC_PATHS}
    assert not set(DOC_PATHS) & set(probe["routes"])


def test_local_development_keeps_openapi_schema_and_docs() -> None:
    probe = _probe_app(APP_ENVIRONMENT="development")

    assert probe["status"]["/openapi.json"] == 200
    assert probe["status"]["/docs"] == 200
    assert probe["status"]["/redoc"] == 200
