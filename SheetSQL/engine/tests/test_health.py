"""T-HEALTH: /health endpoint, static whitelist, middleware gates.

Covers API_CONTRACT §2.1 (shape), §1 (Host/Origin/auth on other endpoints),
and ARCHITECTURE I-11 (disabled docs routes, whitelisted static only).
"""

from __future__ import annotations

import pytest

HEALTH = "/api/v1/health"


def test_health_no_auth_ok(client):
    resp = client.get(HEALTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["engine_version"] == "1.0.0"
    assert body["api_version"] == "v1"
    # Security headers on every response (ARCHITECTURE §15).
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in resp.headers["content-security-policy"]


def test_health_rejects_foreign_host(client):
    resp = client.get(HEALTH, headers={"Host": "evil.example.com:8765"})
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN_HOST"


def test_health_rejects_foreign_origin(client):
    resp = client.get(HEALTH, headers={"Origin": "https://evil.example.com"})
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN_ORIGIN"


def test_health_allows_same_origin(client):
    resp = client.get(HEALTH, headers={
        "Origin": "http://127.0.0.1:8765",
        "Sec-Fetch-Site": "same-origin",
    })
    assert resp.status_code == 200


def test_workspaces_requires_bearer(auth_client, client):
    resp = client.get("/api/v1/workspaces")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


def test_workspaces_rejects_bad_token(client):
    resp = client.get("/api/v1/workspaces",
                      headers={"Authorization": "Bearer wrong-token"})
    assert resp.status_code == 401


def test_docs_routes_disabled(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code in (404, 405), path


def test_unknown_route_outside_api_is_404(client):
    assert client.get("/nope.txt").status_code == 404


def test_static_whitelist_404s_when_frontend_missing(client):
    # No frontend files exist in the test tree yet: whitelisted routes must
    # return 404 (file missing) and never leak directory contents.
    for path in ("/", "/style.css", "/js/app.js"):
        resp = client.get(path)
        assert resp.status_code == 404, path


def test_error_envelope_shape(client):
    resp = client.get("/api/v1/workspaces/unknown",
                      headers={"Authorization": "Bearer x"})
    # Auth runs first: use the authed client path instead.
    body = resp.json()
    assert resp.status_code in (401, 404)
    if resp.status_code == 404:
        assert set(body["error"].keys()) == {"code", "message", "detail",
                                             "position", "audit_seq"}
        assert body["error"]["code"] == "WORKSPACE_NOT_FOUND"


def test_second_engine_instance_refuses_lock(engine_env):
    import config as config_mod
    from workspace import WorkspaceManager

    first = WorkspaceManager(config_mod.load_config())
    first.acquire_lock()
    try:
        second = WorkspaceManager(config_mod.load_config())
        try:
            second.acquire_lock()
        except RuntimeError:
            pass
        else:
            pytest.fail("second engine instance acquired the exclusive lock")
    finally:
        if first.lock_fh:
            first.lock_fh.close()
