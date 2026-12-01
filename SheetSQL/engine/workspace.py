"""SheetSQL workspace orchestration.

Owns (ARCHITECTURE §5): workspace create/delete/recover, directory layout,
lock file, originals store (stream, hash, sidecar, verify), operation gate,
orchestration of execute / reset, child-process supervision. Must not
execute user SQL directly (that is database.py).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import audit as audit_mod
import config as config_mod
import database as db
from errors import (
    DuplicateFileError,
    EngineBusyError,
    FileNotFoundError_,
    LimitExceededError,
    PayloadTooLargeError,
    UnsupportedFormatError,
    WorkspaceNotFoundError,
)

UPLOAD_EXTENSIONS = {".xlsx", ".xls", ".csv", ".ods"}


# ---------------------------------------------------------------------------
# Operation gate (ARCHITECTURE §9)
# ---------------------------------------------------------------------------

class Gate:
    """Reader-writer-style gate with export and upload slots.

    - shared readers (query/preview/tables): concurrent, wait ≤ BUSY_WAIT_S
      during commit/merge/reset swap, else ENGINE_BUSY.
    - export: shared long reader; blocks new mutations (fail fast).
    - execute/reset/resume/import: exclusive mutations, fail fast.
    - upload: one slot, independent of the mutation gate.
    """

    def __init__(self, busy_wait_s: int) -> None:
        self._cond = threading.Condition()
        self._readers = 0
        self._export_active = False
        self._mutation_active = False
        self._drain_requested = False   # merge phase drains readers
        self._upload_slot = threading.Semaphore(1)
        self._busy_wait_s = busy_wait_s

    @contextmanager
    def shared(self, *, long_reader: bool = False):
        with self._cond:
            deadline = time.monotonic() + self._busy_wait_s
            while (self._drain_requested or self._mutation_active) and not long_reader:
                if time.monotonic() > deadline:
                    raise EngineBusyError("engine is applying a change, retry")
                self._cond.wait(timeout=0.2)
            if self._mutation_active and long_reader:
                raise EngineBusyError("a mutation is in progress")
            self._readers += 1
            if long_reader:
                self._export_active = True
        try:
            yield
        finally:
            with self._cond:
                self._readers -= 1
                if long_reader:
                    self._export_active = False
                self._cond.notify_all()

    @contextmanager
    def mutation(self, *, drain_readers: bool = False):
        """Exclusive mutation; one at a time, second request → ENGINE_BUSY."""
        with self._cond:
            if self._mutation_active:
                raise EngineBusyError("another mutating operation is running")
            self._mutation_active = True
            if drain_readers:
                self._drain_requested = True
                deadline = time.monotonic() + self._busy_wait_s
                while self._readers > 0:
                    if time.monotonic() > deadline:
                        self._mutation_active = False
                        self._drain_requested = False
                        raise EngineBusyError("readers did not drain")
                    self._cond.wait(timeout=0.2)
        try:
            yield
        finally:
            with self._cond:
                self._mutation_active = False
                self._drain_requested = False
                self._cond.notify_all()

    @contextmanager
    def upload(self):
        if not self._upload_slot.acquire(blocking=False):
            raise EngineBusyError("another upload is in progress")
        try:
            yield
        finally:
            self._upload_slot.release()

    def mutation_in_progress(self) -> bool:
        with self._cond:
            return self._mutation_active


# ---------------------------------------------------------------------------
# Workspace object and derived state
# ---------------------------------------------------------------------------

@dataclass
class Workspace:
    workspace_id: str
    dir: Path
    state: str = "active"          # active | recovered
    recovery: dict | None = None   # recovery block (API_CONTRACT §3.1)

    @property
    def source_db(self) -> Path:
        return self.dir / "source.db"

    @property
    def working_db(self) -> Path:
        return self.dir / "working.db"

    @property
    def audit_db(self) -> Path:
        return self.dir / "audit.db"

    @property
    def originals_dir(self) -> Path:
        return self.dir / "originals"

    @property
    def staging_dir(self) -> Path:
        return self.dir / "staging"

    @property
    def exports_dir(self) -> Path:
        return self.dir / "exports"

    def audit(self) -> audit_mod.Audit:
        return audit_mod.Audit(self.audit_db)


def workspace_rev(ws: Workspace) -> int:
    """Highest seq among committed import/execute/reset outcomes; 0 if none."""
    events = ws.audit().read_events(after_seq=0, limit=100_000)
    rev = 0
    for ev in events:
        if ev.kind in ("import_outcome", "execute_outcome", "reset_outcome") \
                and ev.data.get("status") == "committed":
            rev = max(rev, ev.seq)
    return rev


# ---------------------------------------------------------------------------
# Workspace manager
# ---------------------------------------------------------------------------

class WorkspaceManager:
    """Owns the single workspace, the engine lock, the token, the gate."""

    def __init__(self, cfg: config_mod.Config) -> None:
        self.cfg = cfg
        self.gate = Gate(cfg.busy_wait_s)
        self.lock_fh = None
        self.workspace: Workspace | None = None
        self.shutting_down = False

    # -- startup helpers (called from app lifespan) ------------------------

    def acquire_lock(self) -> None:
        self.cfg.data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(self.cfg.data_dir, 0o700)
        lock_path = self.cfg.data_dir / "engine.lock"
        self.lock_fh = open(lock_path, "a")
        try:
            fcntl.flock(self.lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(
                "another SheetSQL engine instance is already running"
            ) from exc

    def ensure_token(self) -> Path:
        """Create the owner token if absent; return the path (never the value)."""
        self.cfg.config_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(self.cfg.config_dir, 0o700)
        path = self.cfg.token_path
        if not path.exists():
            import secrets
            path.write_text(secrets.token_urlsafe(32))
        os.chmod(path, 0o600)
        return path

    def verify_token(self, presented: str) -> bool:
        try:
            stored = self.cfg.token_path.read_text().strip()
        except OSError:
            return False
        import hmac
        return hmac.compare_digest(stored, presented)

    def sweep_tmp(self) -> None:
        self.cfg.tmp_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        for entry in self.cfg.tmp_dir.iterdir():
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                try:
                    entry.unlink()
                except OSError:
                    pass

    # -- workspace discovery / creation ------------------------------------

    def existing_workspace_dir(self) -> Path | None:
        if not self.cfg.workspaces_dir.exists():
            return None
        entries = [p for p in self.cfg.workspaces_dir.iterdir() if p.is_dir()]
        return entries[0] if entries else None

    def load_workspace(self, ws_dir: Path) -> Workspace:
        return Workspace(workspace_id=ws_dir.name, dir=ws_dir)

    def create_workspace(self) -> Workspace:
        import secrets
        ws_id = secrets.token_hex(16)  # 32 hex chars, 128 random bits
        ws_dir = self.cfg.workspaces_dir / ws_id
        ws_dir.mkdir(parents=True, mode=0o700)
        os.chmod(ws_dir, 0o700)
        (ws_dir / "originals").mkdir(mode=0o700)
        (ws_dir / "exports").mkdir(mode=0o700)
        db.init_source_db(ws_dir / "source.db")
        db.init_working_db(ws_dir / "working.db")
        ws = Workspace(workspace_id=ws_id, dir=ws_dir)
        ws.audit().init()
        source_sha = db.seal_source(ws.source_db, ws.dir / "source.seal")
        ws.audit().append("session_started", {
            "engine_version": config_mod.ENGINE_VERSION,
            "python_version": ".".join(map(str, config_mod._MIN_PYTHON_VERSION)),
            "sqlite_version": __import__("sqlite3").sqlite_version,
            "effective_limits": self.cfg.effective_limits_report(),
            "source_sha256": source_sha,
        })
        self.workspace = ws
        return ws

    def delete_workspace(self) -> None:
        if self.workspace is None:
            return
        shutil.rmtree(self.workspace.dir, ignore_errors=True)
        if self.workspace.dir.exists():
            raise RuntimeError("workspace directory could not be deleted")
        self.workspace = None

    def mark_recovered(self, ws: Workspace, recovery: dict) -> None:
        ws.state = "recovered"
        ws.recovery = recovery

    # -- originals store (I-1, §6) ------------------------------------------

    def next_file_number(self, ws: Workspace) -> int:
        highest = 0
        for meta in self.list_files(ws):
            try:
                highest = max(highest, int(meta["file_id"].split("_")[1]))
            except (IndexError, ValueError):
                continue
        return highest + 1

    def list_files(self, ws: Workspace) -> list[dict]:
        files = []
        for meta_path in sorted(ws.originals_dir.glob("file_*.meta.json")):
            try:
                files.append(json.loads(meta_path.read_text()))
            except (OSError, json.JSONDecodeError):
                continue
        return files

    def file_meta(self, ws: Workspace, file_id: str) -> dict:
        path = ws.originals_dir / f"{file_id}.meta.json"
        if not path.exists():
            raise FileNotFoundError_(f"unknown file {file_id}")
        return json.loads(path.read_text())

    def store_original(self, ws: Workspace, stream, *, filename: str,
                       confirm_duplicate: bool) -> dict:
        """Stream an upload to a transient file, hash, then accept (I-1)."""
        ext = Path(filename).suffix.lower()
        if ext not in UPLOAD_EXTENSIONS:
            raise UnsupportedFormatError(
                f"extension {ext or '(none)'} not one of .xlsx .xls .csv .ods"
            )
        # Enforce MAX_UPLOAD_BYTES while streaming; discard on overflow.
        limit = self.cfg.max_upload_bytes
        hasher = hashlib.sha256()
        size = 0
        incoming = ws.originals_dir / f".incoming_{os.getpid()}_{time.time_ns()}"
        try:
            with open(incoming, "wb") as fh:
                while True:
                    block = stream.read(1 << 20)
                    if not block:
                        break
                    size += len(block)
                    if size > limit:
                        raise PayloadTooLargeError(
                            "upload exceeded MAX_UPLOAD_BYTES")
                    hasher.update(block)
                    fh.write(block)
                fh.flush()
                os.fsync(fh.fileno())
            digest = hasher.hexdigest()

            # Duplicate detection by SHA-256.
            for meta in self.list_files(ws):
                if meta.get("sha256") == digest and not confirm_duplicate:
                    raise DuplicateFileError(
                        "file already uploaded",
                        detail={"existing_file_id": meta["file_id"]},
                    )

            count = self.next_file_number(ws)
            if count > self.cfg.max_files:
                raise LimitExceededError(
                    "too many files in workspace",
                    detail={"limit": "files_per_workspace",
                            "max": self.cfg.max_files,
                            "observed": count},
                )
            file_id = f"file_{count:03d}"
            final = ws.originals_dir / file_id
            os.rename(incoming, final)
            os.chmod(final, 0o400)
            uploaded_at = audit_mod.now_iso()
            seq = ws.audit().append("file_uploaded", {
                "file_id": file_id, "original_filename": filename,
                "format": ext.lstrip("."), "size_bytes": size,
                "sha256": digest,
            })
            meta = {
                "file_id": file_id, "original_filename": filename,
                "format": ext.lstrip("."), "size_bytes": size,
                "sha256": digest, "uploaded_at": uploaded_at,
                "audit_seq": seq,
            }
            meta_path = ws.originals_dir / f"{file_id}.meta.json"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False))
            os.chmod(meta_path, 0o400)
            out = dict(meta)
            out["status"] = "uploaded"
            out["tables"] = []
            out["workspace_rev"] = workspace_rev(ws)
            return out
        finally:
            if incoming.exists():
                try:
                    incoming.unlink()
                except OSError:
                    pass

    def verify_original(self, ws: Workspace, file_id: str) -> tuple[Path, dict]:
        """Return the original path after hash verification (Download 1)."""
        meta = self.file_meta(ws, file_id)
        path = ws.originals_dir / file_id
        if not path.exists():
            raise FileNotFoundError_(f"original for {file_id} missing")
        digest = db.sha256_file(path)
        if digest != meta["sha256"]:
            from errors import OriginalCorruptedError
            raise OriginalCorruptedError(
                "stored original failed SHA-256 verification")
        return path, meta

    # -- reset (§8.6) --------------------------------------------------------

    def reset(self, ws: Workspace) -> dict:
        with self.gate.mutation(drain_readers=True):
            seq = ws.audit().intent("reset", {})
            try:
                db.verify_source_seal(ws.source_db, ws.dir / "source.seal")
                db.reset_swap(ws.source_db, ws.working_db, self.cfg.tmp_dir, seq)
            except Exception:
                ws.audit().outcome("reset", {}, intent_seq=seq, status="failed")
                raise
            ws.audit().outcome("reset", {}, intent_seq=seq, status="committed")
            return {
                "status": "committed", "audit_seq": seq,
                "workspace_rev": workspace_rev(ws),
            }

    # -- shutdown (§8.4) ------------------------------------------------------

    def graceful_shutdown(self, reason: str, on_workspace_deleting=None) -> None:
        self.shutting_down = True
        if self.workspace is not None:
            if on_workspace_deleting:
                on_workspace_deleting()
            try:
                self.workspace.audit().append("session_ended", {"reason": reason})
            except Exception:
                pass  # deletion proceeds regardless; audit is going away too
            self.delete_workspace()
        try:
            self.sweep_tmp()
        except OSError:
            pass
