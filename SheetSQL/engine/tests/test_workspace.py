"""T-WS/T-AUD/T-SQL subset for Batch 1: workspace lifecycle, upload storage,
reset, audit protocol, authorizer behavior and value encoding.
"""

from __future__ import annotations

import hashlib

import pytest

API = "/api/v1"


def test_workspace_create_and_get(auth_client):
    resp = auth_client.post(f"{API}/workspaces", json={})
    assert resp.status_code == 201
    body = resp.json()
    assert set(body) == {"workspace_id", "state", "created_at",
                         "workspace_rev", "recovery", "files", "limits",
                         "engine"}
    assert body["state"] == "active"
    assert body["workspace_rev"] == 0
    assert body["recovery"] is None
    assert body["limits"]["max_upload_bytes"] == 1024 * 1024
    assert body["engine"]["engine_version"] == "1.0.0"

    got = auth_client.get(f"{API}/workspaces/{body['workspace_id']}")
    assert got.status_code == 200
    assert got.json()["workspace_id"] == body["workspace_id"]


def test_second_workspace_conflict(auth_client):
    auth_client.post(f"{API}/workspaces", json={})
    resp = auth_client.post(f"{API}/workspaces", json={})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "WORKSPACE_EXISTS"


def test_unknown_workspace_404(auth_client):
    resp = auth_client.get(f"{API}/workspaces/{'0' * 32}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "WORKSPACE_NOT_FOUND"


def test_delete_requires_confirm(auth_client):
    ws = auth_client.post(f"{API}/workspaces", json={}).json()["workspace_id"]
    resp = auth_client.delete(f"{API}/workspaces/{ws}")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    resp = auth_client.delete(f"{API}/workspaces/{ws}?confirm=true")
    assert resp.status_code == 200
    assert resp.json() == {"deleted": True}
    assert auth_client.get(f"{API}/workspaces/{ws}").status_code == 404


def test_upload_stores_original_and_lists(auth_client, workspace):
    payload = b"id,name\n1,alice\n"
    resp = auth_client.post(
        f"{API}/workspaces/{workspace}/files?filename=people.csv",
        content=payload,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["file_id"] == "file_001"
    assert body["format"] == "csv"
    assert body["size_bytes"] == len(payload)
    assert body["status"] == "uploaded"
    assert body["tables"] == []
    assert body["sha256"] == hashlib.sha256(payload).hexdigest()

    listed = auth_client.get(f"{API}/workspaces/{workspace}/files").json()
    assert listed["files"][0]["file_id"] == "file_001"

    # Download 1: exact bytes back.
    dl = auth_client.get(f"{API}/workspaces/{workspace}/files/file_001/original")
    assert dl.status_code == 200
    assert dl.content == payload
    assert dl.headers["x-content-sha256"] == body["sha256"]


def test_upload_rejects_bad_extension(auth_client, workspace):
    resp = auth_client.post(
        f"{API}/workspaces/{workspace}/files?filename=virus.exe",
        content=b"MZ", headers={"Content-Type": "application/octet-stream"})
    assert resp.status_code == 415
    assert resp.json()["error"]["code"] == "UNSUPPORTED_FORMAT"


def test_upload_duplicate_requires_confirm(auth_client, workspace):
    payload = b"a,b\n1,2\n"
    url = f"{API}/workspaces/{workspace}/files?filename=one.csv"
    assert auth_client.post(url, content=payload).status_code == 201
    dup = auth_client.post(url, content=payload)
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_FILE"
    assert "existing_file_id" in dup.json()["error"]["detail"]

    dup2 = auth_client.post(url + "&confirm_duplicate=true", content=payload)
    assert dup2.status_code == 201
    assert dup2.json()["file_id"] == "file_002"


def test_upload_enforces_size_limit(auth_client, workspace):
    import app as app_module
    big = b"x" * (app_module.cfg.max_upload_bytes + 1)
    resp = auth_client.post(
        f"{API}/workspaces/{workspace}/files?filename=big.csv",
        content=big, headers={"Content-Type": "application/octet-stream"})
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_log_json_and_markdown(auth_client, workspace):
    payload = b"a\n1\n"
    auth_client.post(f"{API}/workspaces/{workspace}/files?filename=f.csv",
                     content=payload)
    log = auth_client.get(f"{API}/workspaces/{workspace}/log").json()
    kinds = [e["kind"] for e in log["events"]]
    assert "session_started" in kinds and "file_uploaded" in kinds

    md = auth_client.get(f"{API}/workspaces/{workspace}/log.md")
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "SheetSQL session log" in md.text


def test_reset_requires_confirm(auth_client, workspace):
    resp = auth_client.post(f"{API}/workspaces/{workspace}/reset", json={})
    assert resp.status_code == 400
    resp = auth_client.post(f"{API}/workspaces/{workspace}/reset",
                            json={"confirm": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "committed"
    assert body["workspace_rev"] >= 1


def test_shutdown_requires_confirm(auth_client, workspace):
    resp = auth_client.post(f"{API}/shutdown", json={})
    assert resp.status_code == 400


# --- unit-level: authorizer + value encoding --------------------------------

def test_value_encoding():
    from database import encode_value, INT53_MAX
    assert encode_value(None) is None
    assert encode_value("x") == "x"
    assert encode_value(1) == 1
    assert encode_value(INT53_MAX + 1) == {"$int": str(INT53_MAX + 1)}
    assert encode_value(float("nan")) == {"$real": "nan"}
    assert encode_value(float("inf")) == {"$real": "inf"}
    assert encode_value(b"ab") == {"$blob": {"length": 2}}


def test_authorizer_denies_and_allows(tmp_path):
    import database as db
    probe = tmp_path / "probe.db"
    engine = db.connect_engine(probe)
    engine.execute("CREATE TABLE reg (x)")
    engine.commit()
    engine.close()
    registry = frozenset({"reg"})

    wconn, wctx = db.connect_write(probe, registry)
    wconn.execute("INSERT INTO reg VALUES (1)")
    for bad in ("PRAGMA journal_mode=WAL", "ATTACH ':memory:' AS z",
                "CREATE TABLE nope (x)", "SELECT * FROM sqlite_master"):
        with pytest.raises(Exception):
            wconn.execute(bad).fetchall()
    wconn.close()

    rconn, rctx = db.connect_read(probe, probe, registry)
    rconn.execute("SELECT * FROM reg").fetchall()
    with pytest.raises(Exception):
        rconn.execute("INSERT INTO reg VALUES (2)")
    assert rctx.wants_write is True  # drives WRITE_REQUIRES_EXECUTE
    rconn.close()
