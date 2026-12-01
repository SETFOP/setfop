"""SheetSQL FastAPI application: routes, middleware, lifespan, main().

Owns (ARCHITECTURE §5): routes, request/response models, auth/Host/Origin
middleware, security headers, static whitelist, lifespan (startup recovery,
graceful shutdown), main(). Contains no SQL and no file-handling logic.

Batch 1 routes: /health, workspace lifecycle (/workspaces*, /resume, /reset,
/shutdown), file storage endpoints (/files, original download), log endpoints.
Query/execute/preview routes arrive with the import batch (they need the
registry populated).
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

import config as config_mod
import database as db
from errors import (
    ConfirmationRequiredError,
    EngineBusyError,
    ForbiddenHostError,
    ForbiddenOriginError,
    IntegrityError_,
    InternalError,
    InvalidRequestError,
    NotInRecoveryError,
    RecoveryRequiredError,
    SheetSQLError,
    UnauthorizedError,
    WorkspaceExistsError,
    WorkspaceNotFoundError,
    build_envelope,
)
from audit import redact_sql, render_markdown, utc_now_iso
from workspace import Workspace, WorkspaceManager, workspace_rev

logger = logging.getLogger("sheetsql")

STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/style.css": "style.css",
    "/js/app.js": "app.js",
    "/js/api.js": "api.js",
    "/js/state.js": "state.js",
    "/js/render.js": "render.js",
}

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

# In-process state: single workspace id + gate are the only shared state (§9).
cfg: config_mod.Config | None = None
manager: WorkspaceManager | None = None
ui_dir: Path = Path(__file__).resolve().parent.parent  # SheetSQL/ repo root


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class CreateWorkspaceBody(BaseModel):
    replace: bool = False


class ConfirmBody(BaseModel):
    confirm: bool = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def current_workspace(request: Request) -> Workspace:
    ws = manager.workspace
    ws_id = request.path_params.get("workspace_id")
    if ws is None or ws_id != ws.workspace_id:
        raise WorkspaceNotFoundError("no such workspace")
    return ws


def require_active(ws: Workspace) -> None:
    """Mutating operations require state=active (API_CONTRACT §1)."""
    if ws.state == "recovered":
        raise RecoveryRequiredError(
            "workspace is in recovered state; POST …/resume first")


def _python_version() -> str:
    import sys
    return ".".join(map(str, sys.version_info[:3]))


def _first_event_ts(ws: Workspace) -> str | None:
    events = ws.audit().read_events(after_seq=0, limit=1000)
    return events[0].ts if events else None


def _registry_snapshot(ws: Workspace) -> dict[str, dict]:
    conn = db.connect_engine(ws.source_db, readonly=True)
    try:
        return db.registry_tables(conn)
    finally:
        conn.close()


def _file_objects(ws: Workspace) -> list[dict]:
    """File objects as §2.8, with derived status (ARCHITECTURE §7.4)."""
    metas = manager.list_files(ws)
    imported_tables: dict[str, list[str]] = {}
    for table_name, row in _registry_snapshot(ws).items():
        imported_tables.setdefault(row["file_id"], []).append(table_name)

    latest_outcome: dict[str, str] = {}
    for ev in reversed(ws.audit().read_events(after_seq=0, limit=100_000)):
        if ev.kind == "import_outcome" and ev.data.get("status") == "failed":
            fid = ev.data.get("file_id")
            if fid and fid not in latest_outcome:
                latest_outcome[fid] = "import_failed"

    out = []
    for meta in metas:
        fid = meta["file_id"]
        if fid in imported_tables:
            status = "imported"
        elif latest_outcome.get(fid) == "import_failed":
            status = "import_failed"
        else:
            status = "uploaded"
        out.append({
            "file_id": fid,
            "original_filename": meta["original_filename"],
            "format": meta["format"],
            "size_bytes": meta["size_bytes"],
            "sha256": meta["sha256"],
            "uploaded_at": meta["uploaded_at"],
            "status": status,
            "tables": sorted(imported_tables.get(fid, [])),
        })
    return out


def workspace_object(ws: Workspace) -> dict:
    return {
        "workspace_id": ws.workspace_id,
        "state": ws.state,
        "created_at": _first_event_ts(ws),
        "workspace_rev": workspace_rev(ws),
        "recovery": ws.recovery,
        "files": _file_objects(ws),
        "limits": cfg.workspace_limits_report(),
        "engine": {
            "engine_version": config_mod.ENGINE_VERSION,
            "sqlite_version": sqlite3.sqlite_version,
            "python_version": _python_version(),
        },
    }


# ---------------------------------------------------------------------------
# Middleware: Host/Origin/Sec-Fetch-Site, auth, security headers
# ---------------------------------------------------------------------------

def _allowed_hosts() -> tuple[str, str]:
    return (f"127.0.0.1:{cfg.port}", f"localhost:{cfg.port}")


def _allowed_origins() -> tuple[str, str]:
    return (f"http://127.0.0.1:{cfg.port}", f"http://localhost:{cfg.port}")


def _is_static(path: str) -> bool:
    return path in STATIC_FILES


def _error_response(exc: SheetSQLError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content=exc.envelope())


async def security_middleware(request: Request, call_next):
    path = request.url.path

    # Host check (all endpoints; DNS rebinding defense).
    host = request.headers.get("host", "")
    if host not in _allowed_hosts():
        return _error_response(ForbiddenHostError("host not allowed"))

    # Origin check when present.
    origin = request.headers.get("origin")
    if origin is not None and origin not in _allowed_origins():
        return _error_response(ForbiddenOriginError("origin not allowed"))

    # Sec-Fetch-Site when present.
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in ("same-origin", "none"):
        return _error_response(ForbiddenOriginError("cross-site request"))

    # Auth: everything except /health and whitelisted static files.
    if path != "/api/v1/health" and not _is_static(path):
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else None
        if not token or not manager.verify_token(token):
            return _error_response(UnauthorizedError("missing or invalid token"))

    if manager.shutting_down and path != "/api/v1/health":
        return _error_response(EngineBusyError("engine is shutting down"))

    response = await call_next(request)
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response


# ---------------------------------------------------------------------------
# Exception handlers → contract envelope
# ---------------------------------------------------------------------------

async def sheetsql_error_handler(request: Request, exc: SheetSQLError):
    return JSONResponse(status_code=exc.http_status, content=exc.envelope())


async def validation_error_handler(request: Request,
                                   exc: RequestValidationError):
    return JSONResponse(
        status_code=400,
        content=build_envelope("INVALID_REQUEST", "malformed request body"),
    )


async def unhandled_error_handler(request: Request, exc: Exception):
    logger.error("unhandled exception on %s: %s",
                 request.url.path, type(exc).__name__)
    internal = InternalError("internal error")
    return JSONResponse(status_code=500, content=internal.envelope())


# ---------------------------------------------------------------------------
# Lifespan (startup §8.2, graceful shutdown §8.4)
# ---------------------------------------------------------------------------

def startup_sequence() -> None:
    """Startup steps 1–7; step 8 (bind/serve) is main()."""
    global cfg, manager
    cfg = config_mod.load_config()
    manager = WorkspaceManager(cfg)

    manager.acquire_lock()
    manager.ensure_token()
    os.environ["SQLITE_TMPDIR"] = str(cfg.tmp_dir)
    manager.sweep_tmp()
    db.run_authorizer_self_test(cfg.tmp_dir)
    _recover_existing_workspace()
    logger.info("engine started on 127.0.0.1:%s", cfg.port)


def _recover_existing_workspace() -> None:
    ws_dir = manager.existing_workspace_dir()
    if ws_dir is None:
        return
    ws = manager.load_workspace(ws_dir)

    # §8.2 step 7: sweep transients; roll back hot journals by opening each DB.
    for entry in ws.originals_dir.glob(".incoming_*"):
        try:
            entry.unlink()
        except OSError:
            pass
    if ws.staging_dir.exists():
        shutil.rmtree(ws.staging_dir, ignore_errors=True)

    integrity = {}
    for name, path in (("source", ws.source_db), ("working", ws.working_db),
                       ("audit", ws.audit_db)):
        if not path.exists():
            integrity[name] = "missing"
            continue
        try:
            conn = sqlite3.connect(str(path))
            result = conn.execute("PRAGMA quick_check").fetchone()
            conn.close()
            integrity[name] = "ok" if result and result[0] == "ok" else "failed"
        except sqlite3.Error:
            integrity[name] = "failed"

    reconciled: list[dict] = []
    anomalies: list[dict] = []
    can_resume = all(v in ("ok", "missing") for v in integrity.values())

    if integrity.get("audit") == "ok":
        _reconcile_intents(ws, integrity, reconciled, anomalies)

    recovery = {
        "detected_at": utc_now_iso(),
        "integrity": integrity,
        "reconciled": reconciled,
        "anomalies": anomalies,
        "can_resume": can_resume,
    }
    ws.audit().append("recovery_detected", {"integrity": integrity})
    manager.mark_recovered(ws, recovery)
    manager.workspace = ws
    logger.warning("unclean termination detected; workspace %s is recovered",
                   ws.workspace_id)


def _reconcile_intents(ws: Workspace, integrity: dict,
                       reconciled: list, anomalies: list) -> None:
    """ARCHITECTURE §11.4; at most one unresolved operation is possible."""
    working_seq = db.applied_seq_of(ws.working_db) \
        if integrity.get("working") == "ok" else -1
    registry = _registry_snapshot(ws) if integrity.get("source") == "ok" else {}

    for intent in ws.audit().find_unresolved_intents():
        kind = intent.kind  # e.g. execute_intent
        base = kind.replace("_intent", "")
        if kind == "execute_intent" or kind == "reset_intent":
            if working_seq >= intent.seq:
                ws.audit().backfill_outcome(intent, "reconciled_applied", {})
                resolution = "reconciled_applied"
            else:
                ws.audit().backfill_outcome(intent, "interrupted", {})
                resolution = "interrupted"
            reconciled.append({"seq": intent.seq, "kind": base,
                               "resolution": resolution})
        elif kind == "import_intent":
            file_id = intent.data.get("file_id")
            has_rows = any(r["file_id"] == file_id for r in registry.values())
            if has_rows and integrity.get("source") == "ok" \
                    and integrity.get("working") == "ok":
                _recopy_missing_tables(ws, registry)
                ws.audit().backfill_outcome(intent, "reconciled_applied", {})
                resolution = "reconciled_applied"
            else:
                ws.audit().backfill_outcome(intent, "interrupted", {})
                resolution = "interrupted"
            reconciled.append({"seq": intent.seq, "kind": base,
                               "resolution": resolution})


def _recopy_missing_tables(ws: Workspace, registry: dict[str, dict]) -> None:
    """Re-copy registered tables missing from working.db (§8.2 step 7)."""
    engine_src = db.connect_engine(ws.source_db, readonly=True)
    engine_work = db.connect_engine(ws.working_db)
    try:
        existing = {
            row[0] for row in engine_work.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for table_name in registry:
            if table_name in existing:
                continue
            columns = [r[1] for r in engine_src.execute(
                f'PRAGMA table_info("{table_name}")').fetchall()]
            col_list = ", ".join(f'"{c}"' for c in columns)
            engine_work.execute(f'CREATE TABLE "{table_name}" ({col_list})')
            rows = engine_src.execute(
                f'SELECT {col_list} FROM "{table_name}"').fetchall()
            marks = ", ".join("?" for _ in columns)
            engine_work.executemany(
                f'INSERT INTO "{table_name}" VALUES ({marks})', rows)
            engine_work.execute(
                "UPDATE _sheetsql_state SET applied_seq = ?",
                (ws.audit().last_seq(),))
        engine_work.commit()
    finally:
        engine_work.close()
        engine_src.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    startup_sequence()
    yield
    # Graceful shutdown path (§8.4). SIGINT/SIGTERM reach uvicorn's shutdown;
    # workspace deletion runs here. Ctrl+C deletes the workspace (§8.4).
    if manager is not None and not manager.shutting_down:
        manager.graceful_shutdown("engine_stopped")
    logger.info("engine stopped")


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.middleware("http")(security_middleware)
    app.add_exception_handler(SheetSQLError, sheetsql_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
    _register_routes(app)
    return app


# ---------------------------------------------------------------------------
# Static whitelist (I-11)
# ---------------------------------------------------------------------------

def _register_static(app: FastAPI) -> None:
    def serve(rel: str):
        path = ui_dir / rel
        if not path.is_file():
            return Response(status_code=404)
        return FileResponse(path)

    for route, rel in STATIC_FILES.items():
        app.add_api_route(route, lambda rel=rel: serve(rel), methods=["GET"])


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _register_routes(app: FastAPI) -> None:
    _register_static(app)

    @app.get("/api/v1/health")
    def health() -> dict:
        if manager is not None and manager.shutting_down:
            return JSONResponse(status_code=503,
                                content={"status": "shutting_down"})
        return {"status": "ok", "engine_version": config_mod.ENGINE_VERSION,
                "api_version": config_mod.API_VERSION}

    @app.get("/api/v1/workspaces")
    def list_workspaces() -> dict:
        ws = manager.workspace
        if ws is None:
            return {"workspaces": []}
        return {"workspaces": [{
            "workspace_id": ws.workspace_id,
            "state": ws.state,
            "created_at": _first_event_ts(ws),
        }]}

    @app.post("/api/v1/workspaces", status_code=201)
    def create_workspace(body: CreateWorkspaceBody | None = None) -> dict:
        replace = bool(body.replace) if body is not None else False
        if manager.workspace is not None:
            if not replace:
                raise WorkspaceExistsError("a workspace already exists")
            manager.delete_workspace()
        ws = manager.create_workspace()
        return workspace_object(ws)

    @app.get("/api/v1/workspaces/{workspace_id}")
    def get_workspace(request: Request) -> dict:
        return workspace_object(current_workspace(request))

    @app.delete("/api/v1/workspaces/{workspace_id}")
    def delete_workspace(request: Request, confirm: str = "false") -> dict:
        current_workspace(request)  # 404 if unknown id
        if confirm != "true":
            raise ConfirmationRequiredError("confirm=true required")
        if manager.workspace is not None:
            manager.workspace.audit().append("workspace_deleted", {})
            manager.delete_workspace()
        return {"deleted": True}

    @app.post("/api/v1/workspaces/{workspace_id}/resume")
    def resume(request: Request) -> dict:
        ws = current_workspace(request)
        if ws.state != "recovered":
            raise NotInRecoveryError("workspace is not in recovery")
        if ws.recovery and not ws.recovery.get("can_resume", False):
            raise IntegrityError_("integrity check failed; resume refused",
                                  detail={"component": "working"})
        ws.audit().append("session_resumed", {})
        ws.state = "active"
        ws.recovery = None
        return workspace_object(ws)

    @app.post("/api/v1/workspaces/{workspace_id}/reset")
    def reset(request: Request, body: ConfirmBody) -> dict:
        ws = current_workspace(request)
        require_active(ws)
        if not body.confirm:
            raise ConfirmationRequiredError("confirm=true required")
        return manager.reset(ws)

    @app.post("/api/v1/workspaces/{workspace_id}/files", status_code=201)
    async def upload_file(request: Request) -> dict:
        ws = current_workspace(request)
        require_active(ws)
        filename = request.query_params.get("filename")
        if not filename:
            raise InvalidRequestError("filename query parameter is required")
        confirm_duplicate = request.query_params.get(
            "confirm_duplicate", "false") == "true"
        with manager.gate.upload():
            stream = _SyncStream(request.stream())
            with stream:
                return manager.store_original(
                    ws, stream, filename=filename,
                    confirm_duplicate=confirm_duplicate)

    @app.get("/api/v1/workspaces/{workspace_id}/files")
    def list_files(request: Request) -> dict:
        ws = current_workspace(request)
        return {"files": _file_objects(ws), "workspace_rev": workspace_rev(ws)}

    @app.get("/api/v1/workspaces/{workspace_id}/files/{file_id}/original")
    def download_original(request: Request, file_id: str):
        ws = current_workspace(request)
        path, meta = manager.verify_original(ws, file_id)
        ws.audit().append("original_downloaded", {"file_id": file_id})
        return FileResponse(
            path, media_type="application/octet-stream",
            headers={
                "X-Content-SHA256": meta["sha256"],
                "Content-Disposition": _content_disposition(
                    meta["original_filename"]),
            })

    @app.get("/api/v1/workspaces/{workspace_id}/log")
    def log_json(request: Request, after_seq: int = 0, limit: int = 200) -> dict:
        ws = current_workspace(request)
        limit = min(max(limit, 1), 1000)
        events = ws.audit().read_events(after_seq=after_seq, limit=limit)
        return {
            "events": [
                {"seq": e.seq, "ts": e.ts, "kind": e.kind,
                 "ref_seq": e.ref_seq, "data": e.data}
                for e in events
            ],
            "next_after_seq": events[-1].seq if events else after_seq,
            "workspace_rev": workspace_rev(ws),
        }

    @app.get("/api/v1/workspaces/{workspace_id}/log.md")
    def log_markdown(request: Request, redact: str = "false"):
        ws = current_workspace(request)
        events = ws.audit().read_events(after_seq=0, limit=1_000_000)
        shown = [
            type(e)(e.seq, e.ts, e.kind, e.ref_seq,
                    {**e.data, "sql": redact_sql(e.data["sql"])}
                    if isinstance(e.data, dict) and "sql" in e.data else e.data)
            for e in events
        ]
        meta = {
            "workspace_id": ws.workspace_id,
            "generated_at": utc_now_iso(),
            "unclean_termination": ws.state == "recovered",
            "limits": cfg.workspace_limits_report(),
            "engine_versions": {
                "engine_version": config_mod.ENGINE_VERSION,
                "sqlite_version": sqlite3.sqlite_version,
                "python_version": _python_version(),
            },
            "files": manager.list_files(ws),
            "integrity_notes": (ws.recovery or {}).get("reconciled"),
            "anomalies": (ws.recovery or {}).get("anomalies"),
        }
        content = render_markdown(shown, meta)
        ws.audit().append("log_downloaded", {"redact": redact == "true"})
        return Response(
            content=content, media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition":
                     'attachment; filename="sheetsql_session_log.md"'},
        )

    @app.post("/api/v1/shutdown", status_code=202)
    def shutdown(body: ConfirmBody) -> dict:
        if not body.confirm:
            raise ConfirmationRequiredError("confirm=true required")
        manager.shutting_down = True
        threading.Timer(0.2, _do_shutdown).start()
        return {"status": "shutting_down", "deleting_workspace": True}


def _do_shutdown() -> None:
    """Finish the graceful path after the 202 response has been sent."""
    if manager is not None:
        manager.graceful_shutdown("shutdown_requested")


def _content_disposition(filename: str) -> str:
    from urllib.parse import quote
    ascii_fallback = "".join(
        c if (c.isascii() and c.isalnum()) or c in "._- " else "_"
        for c in filename)
    return (f'attachment; filename="{ascii_fallback}"; '
            f"filename*=UTF-8''{quote(filename)}")


class _SyncStream:
    """Adapt FastAPI's async byte stream to a blocking .read() iterator.

    Chunks are pulled by a background thread through a bounded queue, so the
    size limit is enforced while streaming, without trusting Content-Length.
    """

    _SENTINEL = object()

    def __init__(self, agen) -> None:
        import queue
        self._queue = queue.Queue(maxsize=8)
        self._thread = threading.Thread(target=self._pump, args=(agen,),
                                        daemon=True)
        self._thread.start()

    def _pump(self, agen) -> None:
        import asyncio

        async def pull():
            async for chunk in agen:
                self._queue.put(chunk)
            self._queue.put(self._SENTINEL)

        try:
            asyncio.run(pull())
        except Exception:
            self._queue.put(self._SENTINEL)

    def read(self, size: int = -1) -> bytes:
        if size not in (-1, 1 << 20):
            raise ValueError("read(size) supports -1 or 1 MiB only")
        item = self._queue.get()
        if item is self._SENTINEL:
            return b""
        return item

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# ---------------------------------------------------------------------------
# main()
# ---------------------------------------------------------------------------

def main() -> None:
    logging.basicConfig(level=logging.INFO)
    app = create_app()
    port = config_mod.load_config().port
    uvicorn.run(app, host="127.0.0.1", port=port, workers=1, log_level="info")


if __name__ == "__main__":
    main()
