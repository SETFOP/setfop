"""Shared pytest fixtures for the SheetSQL engine test suite.

Isolates every test run in its own SHEETSQL_DATA_DIR / SHEETSQL_CONFIG_DIR
under tmp_path, and provides a TestClient bound to the real host/port so the
Host-allowlist middleware passes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Import engine modules from this directory regardless of invocation cwd.
ENGINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ENGINE_DIR))

_TEST_LIMITS = {
    "MAX_UPLOAD_BYTES": str(1 * 1024 * 1024),          # 1 MiB for tests
    "MAX_DISPLAY_ROWS": "1000",
    "MAX_SQL_CHARS": "100000",
    "QUERY_TIMEOUT_S": "5",
    "EXECUTE_TIMEOUT_S": "5",
    "BUSY_WAIT_S": "1",
    "WORKING_DB_MAX_BYTES": str(64 * 1024 * 1024),
    "AUDIT_DB_MAX_BYTES": str(8 * 1024 * 1024),
}


@pytest.fixture()
def engine_env(tmp_path: Path, monkeypatch) -> dict:
    """Point the engine at a per-test data/config dir and return the env."""
    data_dir = tmp_path / "data"
    config_dir = tmp_path / "config"
    monkeypatch.setenv("SHEETSQL_DATA_DIR", str(data_dir))
    monkeypatch.setenv("SHEETSQL_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("SHEETSQL_TEST_MODE", "1")
    for name, value in _TEST_LIMITS.items():
        monkeypatch.setenv(f"SHEETSQL_LIMIT_{name}", value)
    return {"data_dir": data_dir, "config_dir": config_dir}


@pytest.fixture()
def client(engine_env: dict):
    """A live engine (startup sequence run) with an authenticated client."""
    import app as app_module
    from fastapi.testclient import TestClient

    test_app = app_module.create_app()
    with TestClient(test_app, base_url="http://127.0.0.1:8765") as tc:
        yield tc


@pytest.fixture()
def auth_client(client):
    """TestClient with the Bearer token pre-set from the token file."""
    import app as app_module
    token = app_module.cfg.token_path.read_text().strip()
    client.headers.update({"Authorization": f"Bearer {token}"})
    client.token = token  # type: ignore[attr-defined]
    return client


@pytest.fixture()
def workspace(auth_client):
    """Create a fresh workspace and return its id."""
    resp = auth_client.post("/api/v1/workspaces", json={})
    assert resp.status_code == 201, resp.text
    return resp.json()["workspace_id"]
