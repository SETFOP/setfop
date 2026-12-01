"""SheetSQL audit layer: audit.db, append-only events, intent/outcome protocol.

Owns (ARCHITECTURE §5): audit.db, append-only events, intent/outcome
protocol, reconciliation inputs, log JSON + Markdown rendering, redaction.
Must never touch working.db or source.db (I-4).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import config
from errors import AuditUnavailableError, LimitExceededError

DDL = """CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_seq INTEGER,
    data TEXT NOT NULL)"""


def now_iso() -> str:
    """UTC ISO-8601 with milliseconds and Z (API_CONTRACT §1)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def utc_now_iso() -> str:
    return now_iso()


@dataclass
class AuditEvent:
    seq: int
    ts: str
    kind: str
    ref_seq: int | None
    data: dict


class Audit:
    """Append-only access to audit.db. One connection per operation
    (connections are not pooled, ARCHITECTURE §9)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def init(self) -> None:
        conn = self._connect()
        try:
            conn.execute(DDL)
        finally:
            conn.close()

    def append(self, kind: str, data: dict, *, ref_seq: int | None = None) -> int:
        """Append one event; raise AuditUnavailableError on any failure (I-5)."""
        try:
            conn = self._connect()
        except sqlite3.Error as exc:
            raise AuditUnavailableError("audit.db cannot be opened") from exc
        try:
            size = self.path.stat().st_size
            max_bytes = config.load_config().audit_db_max_bytes
            if size > max_bytes:
                raise LimitExceededError(
                    "audit db over size cap",
                    detail={"limit": "audit_db_size", "max": max_bytes,
                            "observed": size},
                )
            cur = conn.execute(
                "INSERT INTO events (ts, kind, ref_seq, data) VALUES (?, ?, ?, ?)",
                (now_iso(), kind, ref_seq, json.dumps(data, ensure_ascii=False)),
            )
            return int(cur.lastrowid)
        except (LimitExceededError, AuditUnavailableError):
            raise
        except (sqlite3.Error, OSError) as exc:
            raise AuditUnavailableError("audit append failed") from exc
        finally:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def intent(self, kind: str, data: dict) -> int:
        """Append an intent event; must succeed before any mutation (I-5)."""
        return self.append(f"{kind}_intent", data)

    def outcome(self, kind: str, data: dict, *, intent_seq: int,
                status: str) -> int:
        """Append the outcome event for a previously appended intent."""
        return self.append(f"{kind}_outcome", {**data, "status": status},
                           ref_seq=intent_seq)

    def read_events(self, after_seq: int = 0, limit: int = 200) -> list[AuditEvent]:
        conn = self._connect()
        try:
            cur = conn.execute(
                "SELECT seq, ts, kind, ref_seq, data FROM events"
                " WHERE seq > ? ORDER BY seq LIMIT ?",
                (after_seq, limit),
            )
            return [
                AuditEvent(row[0], row[1], row[2], row[3], json.loads(row[4]))
                for row in cur.fetchall()
            ]
        finally:
            conn.close()

    def find_unresolved_intents(self) -> list[AuditEvent]:
        """Intents whose ref_seq is not pointed at by any outcome (§11.4)."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT i.seq, i.ts, i.kind, i.data FROM events i"
                " WHERE i.kind LIKE '%_intent' AND NOT EXISTS ("
                "  SELECT 1 FROM events o WHERE o.ref_seq = i.seq)"
                " ORDER BY i.seq"
            ).fetchall()
            return [AuditEvent(r[0], r[1], r[2], None, json.loads(r[3]))
                    for r in rows]
        finally:
            conn.close()

    def backfill_outcome(self, intent: AuditEvent, status: str,
                         data: dict) -> int:
        return self.append(
            intent.kind.replace("_intent", "_outcome"), data,
            ref_seq=intent.seq,
        )

    def last_seq(self) -> int:
        conn = self._connect()
        try:
            row = conn.execute("SELECT MAX(seq) FROM events").fetchone()
            return int(row[0]) if row and row[0] else 0
        finally:
            conn.close()

    def size_bytes(self) -> int:
        return self.path.stat().st_size


# ---------------------------------------------------------------------------
# Markdown rendering (§11.5)
# ---------------------------------------------------------------------------

def _md_escape(text: str) -> str:
    for ch in "\\`*_{}[]()#+-.!|<>":
        text = text.replace(ch, "\\" + ch)
    return text


def _fence(sql: str) -> str:
    longest = 0
    run = 0
    for ch in sql:
        run = run + 1 if ch == "`" else 0
        longest = max(longest, run)
    return "`" * (longest + 3)


def render_markdown(events: list[AuditEvent], meta: dict) -> str:
    """Render the §11.5 log from audit events plus caller-supplied metadata.

    meta keys: workspace_id, limits, engine_versions, first_ts, last_ts,
    generated_at, unclean_termination (bool), integrity_notes (list),
    files (list of {original_filename, format, size_bytes, sha256}),
    anomalies (list). Redaction of cell values is structural (they are
    never stored).
    """
    out: list[str] = []
    out.append("# SheetSQL session log\n")
    out.append("This log contains no cell values. SQL is stored verbatim; "
               "with `redact=true`, literals are removed heuristically — "
               "this may miss sensitive content.\n")

    out.append("## Session metadata\n")
    out.append(f"- workspace id: `{meta.get('workspace_id', '')}`")
    out.append(f"- first event: {meta.get('first_ts', '-')}")
    out.append(f"- last event: {meta.get('last_ts', '-')}")
    out.append(f"- generated at (end): {meta.get('generated_at', '-')}")
    if meta.get("unclean_termination"):
        out.append("- **Unclean termination detected** (see recovery notes)")
    versions = meta.get("engine_versions") or {}
    out.append(f"- engine {versions.get('engine_version', '?')}, "
               f"SQLite {versions.get('sqlite_version', '?')}, "
               f"Python {versions.get('python_version', '?')}")
    limits = meta.get("limits") or {}
    for key, value in limits.items():
        out.append(f"- limit {key}: {value}")

    if meta.get("integrity_notes") or meta.get("anomalies"):
        out.append("\n## Integrity and recovery notes\n")
        for note in meta.get("integrity_notes") or []:
            out.append(f"- {note}")
        for anomaly in meta.get("anomalies") or []:
            out.append(f"- ANOMALY: {anomaly}")

    out.append("\n## Chronological index\n")
    out.append("| seq | time | kind | outcome | files |")
    out.append("|---|---|---|---|---|")
    for ev in events:
        outcome = ev.data.get("status") if ev.kind.endswith("_outcome") else ""
        files = ",".join(ev.data.get("files_involved") or []) \
            if isinstance(ev.data, dict) else ""
        out.append(f"| {ev.seq} | {ev.ts} | {ev.kind} | {outcome} | {files} |")

    out.append("\n## Operations (SQL, verbatim)\n")
    sql_kinds = ("query", "execute_intent")
    wrote_sql = False
    for ev in events:
        if ev.kind in sql_kinds and isinstance(ev.data, dict) and ev.data.get("sql"):
            wrote_sql = True
            f = _fence(ev.data["sql"])
            out.append(f"### seq {ev.seq} — {ev.kind}\n")
            out.append(f"{f}\n{ev.data['sql']}\n{f}\n")
    if not wrote_sql:
        out.append("(none recorded)\n")

    out.append("\n## Files\n")
    files = meta.get("files") or []
    if not files:
        out.append("(no files uploaded)\n")
    for f in files:
        out.append(f"- **{_md_escape(str(f.get('original_filename', '')))}** "
                   f"({f.get('format', '?')}, {f.get('size_bytes', 0)} bytes, "
                   f"SHA-256 `{f.get('sha256', '')}`)")

    out.append("\n## Exports\n")
    exports = [e for e in events if e.kind in ("export_created", "export_failed")]
    if not exports:
        out.append("(none)\n")
    for ev in exports:
        out.append(f"- seq {ev.seq}: {ev.kind} — "
                   f"{json.dumps(ev.data, ensure_ascii=False)}")

    out.append("\n## Reset history\n")
    resets = [e for e in events if e.kind in ("reset_intent", "reset_outcome")]
    if not resets:
        out.append("(none)\n")
    for ev in resets:
        out.append(f"- seq {ev.seq}: {ev.kind} — {ev.data.get('status', '')}")

    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Redaction (heuristic; §11.5)
# ---------------------------------------------------------------------------

def redact_sql(sql: str) -> str:
    """Replace string/numeric literals and strip comments. Heuristic."""
    lines = []
    for line in sql.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("--"):
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = _strip_block_comments(text)
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            j = i + 1
            while j < n:
                if text[j] == ch:
                    if j + 1 < n and text[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            out.append(ch + "…" + ch if ch == "'" else "…")
            i = j + 1
        elif ch.isdigit():
            j = i
            while j < n and (text[j].isdigit() or text[j] in ".-+eE"):
                j += 1
            out.append("?")
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_block_comments(text: str) -> str:
    while "/*" in text:
        start = text.index("/*")
        end = text.find("*/", start + 2)
        text = text[:start] + ("" if end == -1 else text[end + 2:])
    return text
