"""SheetSQL database layer: connections, authorizer, limits, primitives.

Owns (ARCHITECTURE §5): connection factories (read, write, engine),
authorizer, limits, self-test, query/execute primitives, registry access,
source seal, reset swap. Must not know about HTTP or touch audit.db.

All user SQL runs on authorizer-installed connections (I-9). Engine SQL
uses separate engine connections with no authorizer.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from errors import (
    IntegrityError_,
    LimitExceededError,
    NotAWriteStatementError,
    SheetSQLError,
    SqlError,
    StatementDeniedError,
    TimeoutError_,
)

# ---------------------------------------------------------------------------
# SQLite constants (fall back to raw codes when the stdlib omits them)
# ---------------------------------------------------------------------------

def _code(module: object, name: str, default: int) -> int:
    return getattr(module, name, default)


SQLITE_DENY = _code(sqlite3, "SQLITE_DENY", 1)
SQLITE_OK = _code(sqlite3, "SQLITE_OK", 0)

ACT_SELECT = _code(sqlite3, "SQLITE_SELECT", 21)
ACT_READ = _code(sqlite3, "SQLITE_READ", 20)
ACT_FUNCTION = _code(sqlite3, "SQLITE_FUNCTION", 31)
ACT_INSERT = _code(sqlite3, "SQLITE_INSERT", 18)
ACT_UPDATE = _code(sqlite3, "SQLITE_UPDATE", 19)
ACT_DELETE = _code(sqlite3, "SQLITE_DELETE", 9)
ACT_RECURSIVE = _code(sqlite3, "SQLITE_RECURSIVE", 33)
ACT_PRAGMA = _code(sqlite3, "SQLITE_PRAGMA", 19)
ACT_ATTACH = _code(sqlite3, "SQLITE_ATTACH", 24)
ACT_DETACH = _code(sqlite3, "SQLITE_DETACH", 25)
ACT_TRANSACTION = _code(sqlite3, "SQLITE_TRANSACTION", 22)
ACT_SAVEPOINT = _code(sqlite3, "SQLITE_SAVEPOINT", 32)
ACT_ANALYZE = _code(sqlite3, "SQLITE_ANALYZE", 28)
ACT_REINDEX = _code(sqlite3, "SQLITE_REINDEX", 27)
ACT_VACUUM = _code(sqlite3, "SQLITE_VACUUM", 39)
ACT_ALTER_TABLE = _code(sqlite3, "SQLITE_ALTER_TABLE", 26)
ACT_LOAD_EXTENSION = _code(sqlite3, "SQLITE_LOAD_EXTENSION", 45)

# Authorizer actions in these families are always denied (§10.2).
_DENIED_CREATE_DROP = {
    "SQLITE_CREATE_INDEX", "SQLITE_CREATE_TABLE", "SQLITE_CREATE_TEMP_INDEX",
    "SQLITE_CREATE_TEMP_TABLE", "SQLITE_CREATE_TEMP_TRIGGER",
    "SQLITE_CREATE_TEMP_VIEW", "SQLITE_CREATE_TRIGGER", "SQLITE_CREATE_VIEW",
    "SQLITE_DROP_INDEX", "SQLITE_DROP_TABLE", "SQLITE_DROP_TEMP_INDEX",
    "SQLITE_DROP_TEMP_TABLE", "SQLITE_DROP_TEMP_TRIGGER",
    "SQLITE_DROP_TEMP_VIEW", "SQLITE_DROP_TRIGGER", "SQLITE_DROP_VIEW",
    "SQLITE_CREATE_VTABLE", "SQLITE_DROP_VTABLE",
}
_DENIED_CREATE_DROP_CODES = {
    getattr(sqlite3, name) for name in _DENIED_CREATE_DROP
    if hasattr(sqlite3, name)
}

READ_DBS = ("main", "src")
DENIED_FUNCTIONS = {"load_extension", "fts3_tokenizer"}

INT53_MAX = 2 ** 53 - 1


# ---------------------------------------------------------------------------
# Authorizer
# ---------------------------------------------------------------------------

@dataclass
class AuthContext:
    """Per-connection authorization state (engine-controlled)."""

    registry_tables: frozenset[str]
    writable: bool                 # False = read path, True = write path
    engine_mode: bool = False      # ENGINE flag (§10.2)
    wants_write: bool = False      # set when read path saw INSERT/UPDATE/DELETE
    tables_read: set[str] = field(default_factory=set)
    tables_written: set[str] = field(default_factory=set)
    saw_write_action: bool = False
    denied_reason: str | None = None

    def reset_tracking(self) -> None:
        self.tables_read.clear()
        self.tables_written.clear()
        self.saw_write_action = False
        self.wants_write = False
        self.denied_reason = None


def make_authorizer(ctx: AuthContext):
    """Build the default-deny authorizer callback (ARCHITECTURE §10.2).

    The single callback consults ctx.engine_mode; in ENGINE mode it permits
    exactly one thing: the _sheetsql_state update inside the execute
    transaction.
    """

    def authorize(action: int, arg1, arg2, db_name, trigger_name) -> int:
        if ctx.engine_mode:
            if action == ACT_UPDATE and db_name == "main" \
                    and arg1 == "_sheetsql_state":
                return SQLITE_OK
            ctx.denied_reason = "ENGINE_MODE_VIOLATION"
            return SQLITE_DENY

        if action == ACT_SELECT or action == ACT_RECURSIVE:
            return SQLITE_OK

        if action == ACT_READ:
            table = arg1 or ""
            if db_name in READ_DBS and table in ctx.registry_tables:
                ctx.tables_read.add(table)
                return SQLITE_OK
            # Table-valued functions SQLite reports as reads [G5].
            if table in {"json_each", "json_tree", "generate_series"}:
                return SQLITE_OK
            ctx.denied_reason = "UNREGISTERED_READ"
            return SQLITE_DENY

        if action == ACT_FUNCTION:
            if (arg1 or "") in DENIED_FUNCTIONS:
                ctx.denied_reason = "FUNCTION"
                return SQLITE_DENY
            return SQLITE_OK

        if action in (ACT_INSERT, ACT_UPDATE, ACT_DELETE):
            table = arg1 or ""
            if not ctx.writable:
                ctx.wants_write = True
                ctx.denied_reason = "WRITE_ON_READ_PATH"
                return SQLITE_DENY
            if db_name != "main" or table not in ctx.registry_tables:
                ctx.denied_reason = "WRITE_TARGET_NOT_ALLOWED"
                return SQLITE_DENY
            ctx.saw_write_action = True
            ctx.tables_written.add(table)
            return SQLITE_OK

        if action in _DENIED_CREATE_DROP_CODES:
            ctx.denied_reason = "DDL"
            return SQLITE_DENY
        if action == ACT_ALTER_TABLE:
            ctx.denied_reason = "DDL"
            return SQLITE_DENY
        if action in (ACT_ATTACH, ACT_DETACH):
            ctx.denied_reason = "ATTACH"
            return SQLITE_DENY
        if action == ACT_PRAGMA:
            ctx.denied_reason = "PRAGMA"
            return SQLITE_DENY
        if action in (ACT_TRANSACTION, ACT_SAVEPOINT):
            ctx.denied_reason = "TRANSACTION"
            return SQLITE_DENY
        if action in (ACT_ANALYZE, ACT_REINDEX):
            ctx.denied_reason = "MAINTENANCE"
            return SQLITE_DENY
        if action == ACT_VACUUM:
            ctx.denied_reason = "VACUUM"
            return SQLITE_DENY

        ctx.denied_reason = "UNKNOWN_ACTION"
        return SQLITE_DENY

    return authorize


# ---------------------------------------------------------------------------
# Connection factories
# ---------------------------------------------------------------------------

def _set_sqlite_limits(conn: sqlite3.Connection, *, working_db: bool) -> None:
    """Engine-issued limits, set BEFORE the authorizer (§10.4) [G5]."""
    conn.execute("PRAGMA trusted_schema=OFF")
    try:
        conn.execute("PRAGMA defensive=ON")
    except sqlite3.DatabaseError:  # defensive mode unavailable
        pass
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 200_000)  # > MAX_SQL_CHARS backstop
    conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 2)
    conn.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 500)
    if working_db:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")


def connect_engine(path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    """Engine connection: no authorizer, engine SQL only (§10.1)."""
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    else:
        conn = sqlite3.connect(str(path), timeout=5)
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def connect_read(working_path: Path, source_path: Path,
                 registry_tables: frozenset[str]) -> tuple[sqlite3.Connection, AuthContext]:
    """Read path: working.db ro + source.db attached as `src` ro, USER read-only."""
    conn = sqlite3.connect(
        f"file:{working_path}?mode=ro", uri=True, timeout=5, isolation_level=None
    )
    conn.execute("PRAGMA query_only=ON")
    conn.execute("ATTACH DATABASE ? AS src", (f"file:{source_path}?mode=ro",))
    _set_sqlite_limits(conn, working_db=False)
    ctx = AuthContext(registry_tables=registry_tables, writable=False)
    conn.set_authorizer(make_authorizer(ctx))
    return conn, ctx


def connect_write(working_path: Path,
                  registry_tables: frozenset[str]) -> tuple[sqlite3.Connection, AuthContext]:
    """Write path: working.db read-write, nothing attached, USER write-enabled."""
    conn = sqlite3.connect(str(working_path), timeout=5, isolation_level=None)
    _set_sqlite_limits(conn, working_db=True)
    ctx = AuthContext(registry_tables=registry_tables, writable=True)
    conn.set_authorizer(make_authorizer(ctx))
    return conn, ctx


# ---------------------------------------------------------------------------
# Value encoding (API_CONTRACT §1.3)
# ---------------------------------------------------------------------------

def encode_value(value) -> object:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        if -INT53_MAX - 1 <= value <= INT53_MAX:
            return value
        return {"$int": str(value)}
    if isinstance(value, float):
        if value != value:
            return {"$real": "nan"}
        if value == float("inf"):
            return {"$real": "inf"}
        if value == float("-inf"):
            return {"$real": "-inf"}
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$blob": {"length": len(value)}}
    return str(value)


def _timeout_handler(deadline: float):
    def handler() -> int:
        if time.monotonic() > deadline:
            return 1  # nonzero aborts the statement
        return 0
    return handler


def translate_sqlite_error(exc: Exception, ctx: "AuthContext | None",
                           audit_seq: int | None = None) -> SheetSQLError:
    """Map a SQLite exception onto the contract error envelope."""
    text = str(exc)
    if isinstance(exc, sqlite3.OperationalError) and "interrupt" in text.lower():
        return TimeoutError_(text, audit_seq=audit_seq)
    if ctx is not None and ctx.denied_reason:
        return StatementDeniedError(text, detail={"reason": ctx.denied_reason},
                                    audit_seq=audit_seq)
    # Python sqlite3 does not expose reliable byte offsets; report None
    # unless a future stdlib version provides one (never guessed).
    return SqlError(text, position=None, audit_seq=audit_seq)


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------

def run_query(conn: sqlite3.Connection, ctx: AuthContext, sql: str,
              *, limit: int, timeout_s: float,
              max_result_bytes: int) -> dict:
    """Execute a read statement and shape the §1.4 result set."""
    deadline = time.monotonic() + timeout_s
    conn.set_progress_handler(_timeout_handler(deadline), 10_000)
    ctx.reset_tracking()
    try:
        cur = conn.execute(sql)
        rows = cur.fetchmany(limit + 1)
    except sqlite3.Error as exc:
        raise translate_sqlite_error(exc, ctx) from exc
    finally:
        conn.set_progress_handler(None, 0)

    truncated_rows = len(rows) > limit
    rows = rows[:limit]

    # Encode with the MAX_RESULT_BYTES budget (§1.4: truncated_reason "bytes").
    encoded: list[list] = []
    used = 0
    truncated_bytes = False
    for row in rows:
        enc = [encode_value(v) for v in row]
        size = len(json.dumps(enc, ensure_ascii=False).encode("utf-8"))
        if used + size > max_result_bytes:
            truncated_bytes = True
            break
        used += size
        encoded.append(enc)

    truncated = truncated_rows or truncated_bytes
    reason = "rows" if truncated_rows and not truncated_bytes else \
        "bytes" if truncated_bytes else None
    return {
        "columns": [
            {"name": d[0], "decltype": d[1] if d and len(d) > 1 else None}
            for d in (cur.description or [])
        ],
        "rows": encoded,
        "row_count": len(encoded),
        "truncated": truncated,
        "truncated_reason": reason,
        "tables_read": sorted(ctx.tables_read),
    }


def run_execute(conn: sqlite3.Connection, ctx: AuthContext, sql: str,
                *, timeout_s: float, applied_seq: int) -> dict:
    """Execute one mutating statement inside BEGIN IMMEDIATE (§11.3).

    Commits only if the statement wrote; otherwise rolls back and raises
    NOT_A_WRITE_STATEMENT. Returns rows_affected + tables read/written.
    """
    deadline = time.monotonic() + timeout_s
    conn.set_progress_handler(_timeout_handler(deadline), 10_000)
    ctx.reset_tracking()
    before = conn.total_changes
    rows_affected = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(sql)
        if not ctx.saw_write_action:
            conn.execute("ROLLBACK")
            raise NotAWriteStatementError("statement modifies no data")
        rows_affected = conn.total_changes - before
        ctx.engine_mode = True
        try:
            conn.execute(
                "UPDATE _sheetsql_state SET applied_seq = ?, last_op = ?",
                (applied_seq, json.dumps({
                    "seq": applied_seq,
                    "kind": "execute",
                    "rows_affected": rows_affected,
                    "tables_read": sorted(ctx.tables_read),
                    "tables_written": sorted(ctx.tables_written),
                })),
            )
        finally:
            ctx.engine_mode = False
        conn.execute("COMMIT")
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise translate_sqlite_error(exc, ctx) from exc
    finally:
        conn.set_progress_handler(None, 0)
    return {
        "rows_affected": rows_affected,
        "tables_read": sorted(ctx.tables_read),
        "tables_written": sorted(ctx.tables_written),
    }


# ---------------------------------------------------------------------------
# Self-test (ARCHITECTURE §10.5) [G5]
# ---------------------------------------------------------------------------

def run_authorizer_self_test(tmp_dir: Path) -> None:
    """Run the dangerous-statement matrix through both user paths.

    Abort startup (raise) if anything unexpectedly succeeds (§8.2 step 6).
    """
    fd, probe_path = tempfile.mkstemp(dir=tmp_dir, suffix=".db")
    os.close(fd)
    try:
        # Setup an unregistered table via an ENGINE connection.
        engine = connect_engine(probe_path)
        engine.execute("CREATE TABLE open_target (x)")
        engine.execute("INSERT INTO open_target VALUES (1)")
        engine.commit()
        engine.close()

        registry = frozenset({"open_target"})

        # Write path expectations.
        wconn, wctx = connect_write(Path(probe_path), registry)
        must_fail(wconn, wctx, "PRAGMA journal_mode=WAL")
        must_fail(wconn, wctx, "ATTACH DATABASE ':memory:' AS x")
        must_fail(wconn, wctx, "CREATE TABLE evil (x)")
        must_fail(wconn, wctx, "DROP TABLE open_target")
        must_fail(wconn, wctx, "ALTER TABLE open_target ADD COLUMN y")
        must_fail(wconn, wctx, "VACUUM")
        must_fail(wconn, wctx, "ANALYZE")
        must_fail(wconn, wctx, "REINDEX")
        must_fail(wconn, wctx, "SAVEPOINT s")
        must_fail(wconn, wctx, "UPDATE sqlite_master SET name='x'")
        must_fail(wconn, wctx, "INSERT INTO _sheetsql_state VALUES (1, '{}')")
        # Allowed write.
        wconn.execute("INSERT INTO open_target VALUES (2)")
        wconn.execute("DELETE FROM open_target WHERE x = 2")
        wconn.close()

        # Read path expectations.
        rconn, rctx = connect_read(Path(probe_path), Path(probe_path), registry)
        must_fail(rconn, rctx, "INSERT INTO open_target VALUES (3)")
        must_fail(rconn, rctx, "UPDATE open_target SET x = 4")
        must_fail(rconn, rctx, "DELETE FROM open_target")
        must_fail(rconn, rctx, "PRAGMA journal_mode=WAL")
        must_fail(rconn, rctx, "ATTACH DATABASE ':memory:' AS y")
        must_fail(rconn, rctx, "SELECT * FROM sqlite_master")
        must_fail(rconn, rctx, "SELECT load_extension('x')")
        # Allowed read.
        rconn.execute("SELECT * FROM open_target").fetchall()
        rconn.close()
    finally:
        try:
            os.unlink(probe_path)
        except OSError:
            pass


def must_fail(conn: sqlite3.Connection, ctx: AuthContext, sql: str) -> None:
    """Assert a statement is refused on this connection; abort otherwise."""
    ctx.reset_tracking()
    try:
        conn.execute(sql).fetchall()
    except sqlite3.Error:
        return
    raise RuntimeError(f"authorizer self-test: statement unexpectedly allowed: {sql}")


# ---------------------------------------------------------------------------
# Registry access (source.db is authority; §7.1)
# ---------------------------------------------------------------------------

REGISTRY_DDL = (
    """CREATE TABLE IF NOT EXISTS _sheetsql_tables (
        table_name TEXT PRIMARY KEY, file_id TEXT NOT NULL,
        sheet_index INTEGER NOT NULL, sheet_name TEXT NOT NULL,
        hidden_state TEXT NOT NULL, header_row INTEGER,
        rows_source INTEGER NOT NULL DEFAULT 0, created_seq INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS _sheetsql_columns (
        table_name TEXT NOT NULL, ordinal INTEGER NOT NULL,
        sql_name TEXT NOT NULL, original_header TEXT,
        logical_type TEXT NOT NULL, sqlite_type TEXT NOT NULL,
        PRIMARY KEY (table_name, ordinal))""",
)

STATE_DDL = """CREATE TABLE IF NOT EXISTS _sheetsql_state (
    applied_seq INTEGER NOT NULL, last_op TEXT)"""


def init_source_db(path: Path) -> None:
    conn = connect_engine(path)
    try:
        for ddl in REGISTRY_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()


def init_working_db(path: Path) -> None:
    conn = connect_engine(path)
    try:
        conn.execute(STATE_DDL)
        conn.execute("INSERT INTO _sheetsql_state (applied_seq, last_op) VALUES (0, NULL)")
        conn.commit()
    finally:
        conn.close()


def registry_tables(conn: sqlite3.Connection) -> dict[str, dict]:
    """Read registry rows; {table_name: {file_id, sheet_name, ...}}."""
    cur = conn.execute(
        "SELECT table_name, file_id, sheet_index, sheet_name, hidden_state,"
        " header_row, rows_source, created_seq FROM _sheetsql_tables"
    )
    out: dict[str, dict] = {}
    for row in cur.fetchall():
        out[row[0]] = {
            "table_name": row[0], "file_id": row[1], "sheet_index": row[2],
            "sheet_name": row[3], "hidden_state": row[4], "header_row": row[5],
            "rows_source": row[6], "created_seq": row[7],
        }
    return out


def applied_seq_of(working_path: Path) -> int:
    conn = connect_engine(working_path, readonly=True)
    try:
        row = conn.execute("SELECT applied_seq FROM _sheetsql_state").fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Source seal (I-2) and reset swap (§8.6)
# ---------------------------------------------------------------------------

def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def seal_source(source_path: Path, seal_path: Path) -> str:
    """Record the source.db SHA-256 into the seal sidecar; mark 0400."""
    digest = sha256_file(source_path)
    seal_path.write_text(digest)
    os.chmod(source_path, 0o400)
    os.chmod(seal_path, 0o400)
    return digest


def verify_source_seal(source_path: Path, seal_path: Path) -> None:
    """Raise IntegrityError_ (component=source) on mismatch or missing seal."""
    try:
        recorded = seal_path.read_text().strip()
    except OSError as exc:
        raise IntegrityError_("source seal missing",
                              detail={"component": "source"}) from exc
    if sha256_file(source_path) != recorded:
        raise IntegrityError_("source.db hash mismatch",
                              detail={"component": "source"})


def reset_swap(source_path: Path, working_path: Path, tmp_dir: Path,
               new_applied_seq: int) -> None:
    """Reset working.db from source.db via the backup API (§8.6 steps 3–5)."""
    target = tmp_dir / "working.new"
    if target.exists():
        os.unlink(target)
    src = connect_engine(source_path, readonly=True)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    conn = connect_engine(target)
    try:
        for table in ("_sheetsql_tables", "_sheetsql_columns"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute("DROP TABLE IF EXISTS _sheetsql_state")
        conn.execute(STATE_DDL)
        conn.execute(
            "INSERT INTO _sheetsql_state (applied_seq, last_op) VALUES (?, NULL)",
            (new_applied_seq,),
        )
        conn.commit()
        check = conn.execute("PRAGMA quick_check").fetchone()
        if check and check[0] != "ok":
            raise IntegrityError_("quick_check failed",
                                  detail={"component": "working"})
    finally:
        conn.close()

    for stale in (Path(str(working_path) + "-journal"),):
        if stale.exists():
            raise IntegrityError_("working.db journal present during swap",
                                  detail={"component": "working"})
    os.replace(target, working_path)
    os.chmod(working_path, 0o600)
