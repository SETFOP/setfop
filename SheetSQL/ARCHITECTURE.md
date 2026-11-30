# SheetSQL by SETFOP — ARCHITECTURE

| | |
|---|---|
| Spec revision | V1 frozen, rev 1 (2026-11-30) |
| Authority | This file defines structure and behavior. `API_CONTRACT.md` defines the HTTP surface. `DECISIONS.md` records why. Conflicts are resolved in this order: DECISIONS > API_CONTRACT > ARCHITECTURE; a conflict is a documentation bug to be fixed, not a choice for the implementer. |
| Verification | Nothing in this document is verified unless §20 says so. Items needing a test are marked **[G#]** (gate) and are specified in `TEST_PLAN.md`. |

---

## 1. Scope and status

SheetSQL is a single-owner, local-first workbench: upload spreadsheets (XLSX, XLS, CSV, ODS), have each worksheet become a SQL table, run SQL (SELECT/INSERT/UPDATE/DELETE), and download three independent outputs: the **original** bytes, a **session log**, and a **modified** workbook/CSV.

**In scope for V1:** local operation on a WSL Ubuntu engine, one active workspace, three databases per workspace, audit log with crash reconciliation, interrupted-session recovery, additional imports into a live workspace, XLSX/CSV export.

**Out of scope for V1:** remote access of any kind (VPN, tunnel, port exposure), multi-user, multiple workspaces, schema changes by users, undo/snapshots, XLS/ODS export, preservation of formulas/styles/merges/charts/macros, single-file removal, schema editing.

Remote use from other devices (office laptop, iPhone, iPad) is **not available in V1**. On those devices the GitHub Pages copy shows an "engine offline" shell only.

## 2. Topology

```
Owner's Windows laptop
├─ Browser ──► http://127.0.0.1:8765/            (same-origin: UI + API)
└─ WSL Ubuntu 24.04
   └─ Python engine (FastAPI, 1 worker, bound to 127.0.0.1)
      ├─ serves whitelisted static files (index.html, style.css, js/*)
      ├─ serves /api/v1/*
      ├─ spawns short-lived child processes for import and export
      └─ data dir on WSL ext4 (outside the Git repo)

GitHub Pages: https://setfop.in/SheetSQL/   → static copy of the UI
   • never calls the engine; renders the "engine offline / run locally" shell
```

- **Mode detection (frontend):** if `location.hostname` is `127.0.0.1` or `localhost`, the page is in *local mode* and talks to the same origin. Otherwise it is in *shell mode* and issues **no** API requests. No cross-origin configuration (CORS) exists anywhere.
- **Use `http://127.0.0.1:8765/`** (not `localhost`) consistently: they are different origins with separate `sessionStorage`.
- WSL2 localhost forwarding from Windows to a WSL listener is assumed, not verified **[G11]**. Reachability from the LAN must be confirmed to be refused **[G11]**.

## 3. Invariants

Implementers and reviewers treat these as non-negotiable. Each maps to tests in `TEST_PLAN.md`.

| # | Invariant |
|---|---|
| I-1 | Original uploaded bytes are never modified, renamed, replaced or reconstructed. Stored once (`O_EXCL`), mode `0400`, SHA-256 recorded at upload and re-verified before every download. |
| I-2 | `source.db` is never modified by user SQL. It changes only during an import merge, under the exclusive gate, and is re-sealed (hash recorded) afterwards. |
| I-3 | User write statements reach only `working.db`, only through the write path, only on registered tables in schema `main`. |
| I-4 | `audit.db` is never opened by a connection that runs user SQL, is never reachable through SQL, survives reset, and is deleted only with the workspace. |
| I-5 | No mutating operation starts unless its intent event is durably committed to `audit.db`. If the audit append fails, the operation is refused (fail closed). |
| I-6 | Every committed change to `working.db` records `applied_seq` (and the operation record) in the **same transaction** as the change. |
| I-7 | Formulas are never executed or recalculated. No exported string cell may become a formula. |
| I-8 | Runtime writes happen only under the data dir and config dir. The engine never writes inside the repository. |
| I-9 | All user SQL runs on a connection with the authorizer installed (default-deny). Engine SQL uses separate engine connections. |
| I-10 | Identifiers derived from untrusted text are sanitized and quoted; values are bound as parameters. Table names in URLs are validated against the registry. |
| I-11 | Only whitelisted static files are served. FastAPI docs/OpenAPI/Redoc routes are disabled. |
| I-12 | Cell values and result sets are never written to the audit log or application logs. |
| I-13 | At most one workspace exists. |
| I-14 | Cleanup is guaranteed only on the graceful shutdown path. Ungraceful termination is handled by startup recovery, never promised away. |

## 4. Technology and dependencies

| Layer | Choice | Status |
|---|---|---|
| Frontend | HTML5, CSS3, vanilla JS, native ES modules, no build step, no framework | Frozen |
| Backend | Python **≥ 3.12**, FastAPI, Uvicorn (1 worker) | Frozen |
| SQL engine | SQLite ≥ 3.35 via stdlib `sqlite3` (verified at startup) | Frozen |
| Spreadsheet reading | `python-calamine` (XLSX/XLS/ODS) + stdlib `csv` | Selected, **pending reader spike [G4]** |
| XLSX writing | `XlsxWriter` (constant-memory mode) | Selected, **pending [G8, G12]** and BENCHMARKS B-9 |
| Polars | **Not in V1 baseline.** Added only if spike/benchmarks prove plain Python on calamine/csv misses targets; requires a DECISIONS entry | Excluded by default |
| OpenPyXL | **Not in V1 baseline.** Added only if the spike shows a required capability (e.g. formula-cache detection, sheet visibility) is unobtainable otherwise | Excluded by default |
| defusedxml | Only if the engine itself must parse XML in Python | Conditional |

Runtime requirements are pinned to exact versions in `engine/requirements.txt` once the spike fixes them. Test-only dependencies live in `engine/requirements-dev.txt`. No dependency may be added without a DECISIONS entry.

Stdlib modules assumed: `sqlite3`, `csv`, `zipfile`, `hashlib`, `secrets`, `hmac`, `subprocess`, `resource`, `ctypes` (for `PR_SET_PDEATHSIG`), `fcntl` (lock file).

## 5. Repository layout and module contract

Everything lives under `SheetSQL/`. Nothing outside it is added or edited.

```
SheetSQL/
├── index.html
├── style.css
├── js/            app.js  api.js  state.js  render.js
├── README.md  ARCHITECTURE.md  API_CONTRACT.md  DECISIONS.md  TEST_PLAN.md  BENCHMARKS.md
├── .gitignore                 (venv, caches, generated fixtures, exports)
└── engine/
    ├── app.py  config.py  errors.py  workspace.py  database.py
    ├── audit.py  importer.py  exporter.py
    ├── requirements.txt  requirements-dev.txt
    └── tests/  conftest.py  fixtures/(generate.py, README)  test_*.py
```

Additions to the Round 3 tree (`API_CONTRACT.md`, `.gitignore`, `requirements-dev.txt`, `conftest.py`, `fixtures/generate.py`) are recorded as D-46.

**Dependency rule:** `app → workspace → {database, audit, importer, exporter} → {config, errors}`. The four middle modules **never import each other**; `workspace.py` orchestrates. `importer.py` and `exporter.py` are also executable entry points for child processes and import only `config`/`errors`.

| Module | Owns | Must not |
|---|---|---|
| `app.py` | Routes, request/response models, auth/Host/Origin middleware, security headers, static whitelist, lifespan (startup recovery, graceful shutdown), `main()` | Contain SQL or file-handling logic |
| `config.py` | Limits, paths, port, env parsing, effective-limit report, `fault_point(name)` test hook | Contain behavior beyond that |
| `errors.py` | Error codes, exception classes, envelope builder, code→HTTP map | |
| `workspace.py` | Workspace create/delete/recover, directory layout, lock file, originals store (stream, hash, sidecar, verify), operation gate, orchestration of import merge / execute / reset / export, child-process supervision | Execute user SQL directly |
| `database.py` | Connection factories (read, write, engine), authorizer, limits, self-test, query/execute primitives, registry access, source seal, reset swap, merge primitives | Know about HTTP; touch `audit.db` |
| `audit.py` | `audit.db`, append-only events, intent/outcome protocol, reconciliation logic, log JSON + Markdown rendering, redaction | Touch `working.db` or `source.db` |
| `importer.py` | Preflight, readers, inference, naming, staging DB, import report (child process) | Write to `source.db`/`working.db` |
| `exporter.py` | Reads `working.db` read-only, writes XLSX/CSV artifacts, sheet-name rules, warnings (child process) | Write to any database |
| `js/api.js` | The only `fetch` caller; token header; envelope→exception | Touch the DOM |
| `js/state.js` | In-memory UI state, state machine | Touch the DOM or `fetch` |
| `js/render.js` | DOM output via `textContent` only | Use `innerHTML`/`insertAdjacentHTML`/`eval` |
| `js/app.js` | Wiring, health polling, dialogs, bootstrapping | Call `fetch` |

## 6. Storage layout and permissions

```
~/.config/sheetsql/owner_token            0600  (dir 0700)       [SHEETSQL_CONFIG_DIR]
~/.local/share/sheetsql/                  0700                      [SHEETSQL_DATA_DIR]
├── engine.lock                           exclusive flock held for process lifetime
├── tmp/                                  SQLITE_TMPDIR and engine temp files
└── workspaces/
    └── <workspace_id>/                   0700; id = 32 hex chars from 128 random bits
        ├── originals/
        │   ├── file_001                  0400  exact uploaded bytes
        │   ├── file_001.meta.json        0400  written once at acceptance
        │   └── .incoming_*               transient during upload
        ├── source.db                     0400 except during an import merge
        ├── working.db                    0600
        ├── audit.db                      0600
        ├── staging/                      per-import child output, deleted after merge
        └── exports/<export_id>/          artifacts; expire after 1 h
```

- The engine **refuses to start** if the data dir resolves under `/mnt/` (Windows drive mounts).
- `file_NNN` identifiers are sequential and never reused within a workspace.
- `file_NNN.meta.json` holds: `file_id`, `original_filename`, `format`, `size_bytes`, `sha256`, `uploaded_at`, `audit_seq` of the upload event. It is the only record of an upload that does not require a database write.
- The token and lock live outside the workspace so workspace deletion never removes them.
- `0400` permissions protect against mistakes, not against other processes running as the same Unix user.

## 7. Persistent data model

### 7.1 `source.db`
- User tables: one per imported worksheet.
- `_sheetsql_tables(table_name PK, file_id, sheet_index, sheet_name, hidden_state, header_row, rows_source, created_seq)`; `hidden_state ∈ {visible, hidden, very_hidden}`.
- `_sheetsql_columns(table_name, ordinal, sql_name, original_header, logical_type, sqlite_type)`; `logical_type ∈ {text, integer, real, bool, date, datetime, time}`.
- The registry here is the **only authority** for table↔file↔sheet mapping.

### 7.2 `working.db`
- Copies of the user tables, initially identical to `source.db`.
- `_sheetsql_state(applied_seq, last_op)` — one row; `last_op` is JSON: `{seq, kind, rows_affected, tables_read, tables_written}`. Written only by the engine (authorizer ENGINE mode).
- Registry tables are **not** present in `working.db` (dropped from the temp copy at reset; never copied at merge).

### 7.3 `audit.db`
Append-only table `events(seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, ref_seq INTEGER NULL, data TEXT)`. `ts` is UTC ISO-8601 with milliseconds. `data` is JSON; schema per kind in §11.2. Rows are never updated or deleted.

### 7.4 Derived state (no extra store)
| Value | Derived from |
|---|---|
| File list and metadata | `originals/*.meta.json` |
| File status `uploaded / imported / import_failed` | Registry rows with that `file_id` (imported); else the latest `import_outcome` for that file (failed); else uploaded |
| `created_at` | First `session_started` event |
| `state` (`active`/`recovered`) | Latest of `recovery_detected` / `session_resumed` |
| `workspace_rev` | Highest `seq` among committed mutating outcomes (import, execute, reset); `0` if none |

## 8. Workspace lifecycle

### 8.1 States
- **active** — normal operation.
- **recovered** — an unclean prior termination was detected at startup. Reads, downloads and exports work; mutations (upload, import, execute, reset) return `409 RECOVERY_REQUIRED` until the owner calls `resume`. If an integrity check failed, `resume` is refused (`INTEGRITY_ERROR`) and only the originals and the log (if `audit.db` is intact) remain available, plus discard.

### 8.2 Startup sequence (in order; any failure aborts startup with a clear message)
1. Verify Python ≥ 3.12 and SQLite ≥ 3.35.
2. Resolve dirs; refuse `/mnt/*`; create with `0700`.
3. Take exclusive `flock` on `engine.lock` (second engine instance exits).
4. Create the token if absent (`secrets.token_urlsafe(32)`, `0600`). Print the token **file path**, never the token.
5. Export `SQLITE_TMPDIR=<data>/tmp`; sweep stale files in `tmp/`.
6. Run the **authorizer self-test** (§10.5). Refuse to start on any unexpected success.
7. If a workspace directory survives: remove `.incoming_*` and `staging/`; open each DB once so SQLite rolls back any hot journal (never delete `-journal` files by hand); run `PRAGMA quick_check` on all three; reconcile the audit (§11.4); re-copy tables registered in `source.db` but missing from `working.db`; append `recovery_detected`; set state **recovered**.
8. Bind `127.0.0.1:<port>` (default `8765`) and serve.

### 8.3 Event behavior

| Event | Behavior |
|---|---|
| Browser refresh / tab close | Nothing is deleted. The tab rebuilds from `GET /workspaces`. The token survives refresh (`sessionStorage`) but not tab close; re-entry is required. |
| Explicit shutdown (`POST /shutdown`) or SIGINT/SIGTERM | Graceful path (§8.4): workspace **deleted**. |
| SIGKILL, crash, `wsl --terminate`, `wsl --shutdown`, power loss | No cleanup runs. Next startup enters recovery (step 7). The workspace, originals and log remain until the owner discards or resumes. |
| Laptop sleep/hibernate | Process survives; workspace persists. |
| Import fails halfway | Staging discarded; `source.db`/`working.db` untouched (merge is atomic per file); original retained and downloadable; file status `import_failed`; may be retried with different options. |
| Export fails | Temp output removed; databases untouched; `export_failed` logged; partial artifacts never served. |
| Same file uploaded twice | SHA-256 match → `409 DUPLICATE_FILE` and the stream is discarded; with `confirm_duplicate=true` a new `file_id` is created and its tables get numeric suffixes. Never silently deduplicated. |
| Reset | `working.db` restored from `source.db` (§8.6); audit history preserved. |
| Additional import after edits | New tables added to both DBs; existing `working.db` tables are untouched (§12.5). |

### 8.4 Graceful shutdown
1. Set `shutting_down`; new requests receive `503 ENGINE_BUSY`; `/health` reports it.
2. Interrupt in-flight SQL (`connection.interrupt()`); those statements roll back and are logged `interrupted`.
3. Terminate children (SIGTERM, then SIGKILL after 5 s).
4. Append `session_ended`.
5. Close all connections; recursively delete `workspaces/<id>/` and `tmp/*`; verify absence.
6. Release lock; exit 0.

A second Ctrl+C or an OS kill during steps 2–5 skips cleanup; startup recovery handles the result. **Ctrl+C in the terminal deletes the workspace without a UI warning**; the UI path (`POST /shutdown`) shows a dialog listing the three downloads first. This is documented in the README.

### 8.5 Deletion semantics
Deletion removes originals, all three databases, staging, exports and tmp. It is **not secure erase**: on WSL ext4 inside a VHDX, deleted blocks may persist and the virtual disk does not shrink automatically. There is no idle expiry in V1 (D-18); an abandoned running engine keeps data indefinitely.

### 8.6 Reset
1. Intent event (`reset_intent`, seq *r*).
2. Take the exclusive gate (§9). Verify `source.db` against its last recorded SHA-256; mismatch → fail with `INTEGRITY_ERROR`, nothing changed.
3. Use SQLite's **backup API** to copy `source.db` into `tmp/working.new`.
4. In the copy: drop `_sheetsql_tables` and `_sheetsql_columns`; create `_sheetsql_state` with `applied_seq = r`; run `quick_check`; fsync.
5. Close every connection to `working.db`; confirm no `working.db-journal` exists; `os.replace(tmp/working.new, working.db)`; fsync the directory.
6. Outcome event `committed`.

Reset restores **all** files' tables, including files imported after earlier edits; it discards all modifications to `working.db`.

## 9. Concurrency model

- One Uvicorn worker. State lives on disk; no per-session in-memory dictionaries (the single active workspace id and the gate are the only in-process state).
- Synchronous work runs in the threadpool; child processes are supervised from threads.
- **Connections are per-operation, not pooled.** This keeps merge/reset/swap free of stale handles.
- **Journal mode:** SQLite default rollback journal (`DELETE`) on all three DBs; `synchronous=FULL` on `working.db` and `audit.db` (D-31). WAL is rejected for V1 because of sidecar files and the copy/swap/delete interactions; revisit only on benchmark evidence **[B-12]**.

**Gate rules**

| Operation | Class | Behavior while running |
|---|---|---|
| Query, preview, table list | shared (reader) | Allowed concurrently with each other, with execute (SQLite locks apply), and with the *parse phase* of an import. Waits ≤ 5 s during a commit/merge/reset swap, else `ENGINE_BUSY`. |
| Export | shared (long reader) | While any export runs, execute/import-merge/reset/resume fail fast with `ENGINE_BUSY`. |
| Execute, reset, resume | exclusive mutation | One at a time; second request → `ENGINE_BUSY`. |
| Import | exclusive mutation for the **whole** operation (intent→outcome) | Other mutations get `ENGINE_BUSY`. Merge phase additionally drains readers (≤ 5 s) and blocks new ones. |
| Upload | single upload slot | One upload stream at a time; independent of the mutation gate. |
| Original/log download, `/health`, `GET /workspaces` | none | Always available (except during shutdown). |

Rationale for whole-operation exclusivity on import: the audit protocol assumes **at most one mutating operation in flight** so `applied_seq` comparisons are unambiguous.

## 10. SQL permission model

Threat model: accidents, cross-site requests and hostile spreadsheet content. The authorizer is **not** a hard sandbox against an adversarial SQL author and is not claimed to be (§16).

### 10.1 Connections

| Connection | Opens | Attached | Authorizer | Used for |
|---|---|---|---|---|
| **Read** | `working.db` `mode=ro`, `query_only=ON` | `source.db` as `src`, `mode=ro` | USER, read-only | `/query`, preview, `?source=true` preview |
| **Write** | `working.db` read-write | **nothing** (no `src`) | USER, write-enabled | `/execute` |
| **Engine** | any engine-owned file | as needed | none (engine SQL only) | import merge, reset, reconciliation, registry reads |
| **Audit** | `audit.db` | — | none | `audit.py` only |
| **Export child** | `working.db` `mode=ro` | — | none (engine SQL only) | exporter |

`src` exists only on the read path. A write statement naming `src.*` fails at name resolution on the write path **and** is denied by the authorizer on the read path.

### 10.2 Authorizer: default-deny

The callback is installed **after** engine setup pragmas and the `src` attach. Anything not listed Allow is Deny.

| Action | Read path | Write path |
|---|---|---|
| `SELECT`, `RECURSIVE` | Allow | Allow |
| `READ` (db, table) | Allow iff db ∈ {`main`, `src`} and table ∈ **registry table names** (or `json_each`, `json_tree`, `generate_series` if SQLite reports them as reads **[G5]**) | Allow iff db = `main` and table in registry |
| `FUNCTION` | Allow except `load_extension`, `fts3_tokenizer` | Same |
| `INSERT`/`UPDATE`/`DELETE` | **Deny and flag `wants_write`** (→ `WRITE_REQUIRES_EXECUTE`) | Allow iff db = `main` and table in registry |
| Every `CREATE_*`, `DROP_*`, `ALTER_TABLE`, `CREATE_VTABLE`, `DROP_VTABLE` (including TEMP, INDEX, TRIGGER, VIEW) | Deny | Deny |
| `ATTACH`, `DETACH` | Deny | Deny |
| `PRAGMA` | Deny | Deny |
| `TRANSACTION`, `SAVEPOINT` | Deny | Deny |
| `ANALYZE`, `REINDEX` | Deny | Deny |
| `VACUUM`, `VACUUM INTO` | See §10.3 | See §10.3 |
| Any other/unknown action code | Deny | Deny |

Consequences of the registry **allowlist on READ**: `sqlite_master`, `sqlite_sequence`, `_sheetsql_*`, `pragma_*` table-valued functions, `dbstat`, `sqlite_dbpage` and all unregistered objects are unreadable. Schema is exposed through `/tables`.

**ENGINE mode flag:** the single authorizer callback consults an engine-controlled mode. In ENGINE mode it permits exactly one thing: the `_sheetsql_state` update inside the execute transaction. The mode is set only inside a try/finally block and verified reset to USER by tests **[T-SQL-40]**.

### 10.3 VACUUM and filesystem-affecting statements — test-gated **[G5]**
SQLite exposes no authorizer action code for VACUUM, and authorizer coverage of every internal step is **not assumed**. Required defenses, all of which must be tested on the real WSL build:
1. Read path: `mode=ro` + `query_only`.
2. Write path: user SQL always runs inside an engine-issued `BEGIN IMMEDIATE`, in which SQLite is expected to refuse `VACUUM`.
3. A first-token backstop rejects `VACUUM`, `ATTACH`, `DETACH`, `PRAGMA`, `ANALYZE`, `REINDEX`, `BEGIN`, `COMMIT`, `ROLLBACK`, `SAVEPOINT`, `RELEASE`, `CREATE`, `DROP`, `ALTER`, `EXPLAIN` (on `/execute`). This is **secondary only**; primary protection is structural + authorizer.
If any statement in the matrix (TEST_PLAN §T-SQL) creates a file or modifies `source.db`/`audit.db`, the engine must not be released.

### 10.4 Statement and resource limits
- One statement per request (Python `sqlite3` rejects multiple; test confirms). No bound parameters in V1.
- `setlimit`: SQL length (`MAX_SQL_CHARS`), value length (10 MB). `trusted_schema=OFF`; defensive mode if available; extension loading disabled **[G5]**.
- `max_page_count` on `working.db`; heap limits via PRAGMA set by the engine before the authorizer **[G5]**.
- Progress handler enforces `QUERY_TIMEOUT_S` / `EXECUTE_TIMEOUT_S` → `TIMEOUT`; `interrupt()` for shutdown.
- `/execute` on a statement that performs no INSERT/UPDATE/DELETE (the authorizer saw none) → `NOT_A_WRITE_STATEMENT`, rolled back, logged.
- `RETURNING` output is discarded; rows affected = `total_changes` delta.
- Constraint errors and SQLite messages are truncated to 500 chars; value-echo is tested **[T-AUD-30]**.

### 10.5 Startup self-test
Against a throwaway in-memory + temp-file DB pair, run the full dangerous-statement matrix through both connection paths. Any unexpected success aborts startup. This re-validates **[G5]** after any Ubuntu/Python upgrade.

## 11. Audit and recovery

### 11.1 Principles
`audit.db` is the structured source of truth; the Markdown log is a rendered view. Events are append-only. Mutating operations use an **intent event** and an **outcome event** (`ref_seq` = intent `seq`). Non-mutating operations log one event after completion; if that append fails, the operation returns `AUDIT_UNAVAILABLE` and no result is returned (fail closed).

### 11.2 Event kinds (data payloads, no cell values)
| Kind | Payload highlights |
|---|---|
| `session_started` | engine/Python/SQLite versions, effective limits, `source_sha256` |
| `file_uploaded` / `file_upload_rejected` | file_id, filename, format, size, sha256 / reason |
| `import_intent` / `import_outcome` | file_id, options; status, tables, warnings summary, `source_sha256_after`, duration |
| `query` | sql, outcome ok/failed, rows_returned, truncated, tables_read, files_involved, error_code, duration |
| `execute_intent` / `execute_outcome` | sql; status, rows_affected, tables_read, tables_written, files_involved, error_code, duration |
| `reset_intent` / `reset_outcome` | status |
| `export_created` / `export_failed` | scope, format, tables, artifact names+sha256, `audit_seq_reflected`, warning codes |
| `original_downloaded` / `log_downloaded` | file_id / redact flag |
| `recovery_detected` / `reconciliation` / `session_resumed` | integrity results; per-operation resolution |
| `anomaly` | description (no values) |
| `shutdown_requested` / `session_ended` | reason |

Outcome `status ∈ {committed, failed, interrupted, reconciled_applied}`.

### 11.3 Execute protocol
1. Append `execute_intent` (full SQL) to `audit.db`, `synchronous=FULL`. Failure → refuse (I-5).
2. Write connection: `BEGIN IMMEDIATE` → statement → (ENGINE mode) update `_sheetsql_state` with `applied_seq`, rows affected, tables → `COMMIT`.
3. Append `execute_outcome` (`committed` or `failed` with error code; on failure the transaction was rolled back: "failed, nothing applied").
Import follows the same protocol (§12.5) with `import_*`; reset per §8.6.

Tables read/written come from the authorizer at prepare time and are mapped to files through the registry. **No SQL parsing** is used.

### 11.4 Reconciliation (startup; at most one operation can be unresolved)
| Audit state | `working.db` `applied_seq` | Resolution |
|---|---|---|
| Intent only | `< seq` | Outcome `interrupted` (not applied) |
| Intent only | `≥ seq` | Outcome `reconciled_applied`; rows/tables taken from `last_op` |
| `committed` | `< seq` | **`anomaly`** logged, never silently repaired |
| `failed` | `≥ seq` | **`anomaly`** logged |
| Import intent, tables for its `file_id` present in `source.db` registry | n/a | Re-copy missing tables to `working.db`, set `applied_seq`, outcome `reconciled_applied`; source hash re-baselined (tamper between merge and crash is undetectable — documented limitation) |
| Import intent, no registry rows | n/a | `interrupted`; staging deleted |

Reset participates via its own seq stamped into the swapped file.

### 11.5 Markdown log (`GET …/log.md`)
Generated on demand; filename `sheetsql_session_log.md`. Structure:
1. Session metadata (workspace id, first event, last event, generation time as "end", unclean-termination notices, engine/SQLite versions, limits).
2. Integrity and recovery notes (reconciliations, anomalies).
3. **Per file**: name, format, size, SHA-256, import attempts/outcomes, warnings, sheet→table table (rows, columns), then operations touching **only** that file's tables (full SQL).
4. **Cross-file operations**: statements touching tables from ≥ 2 files, listing all participating tables and files.
5. Unattributed operations (touch no registered table, or failed before resolution).
6. Chronological index (seq, time, kind, outcome, files).
7. Exports (scope, format, artifact SHA-256, `audit_seq_reflected`).
8. Reset history.

Privacy: no cell values or result rows. SQL is stored verbatim; `?redact=true` replaces literals and strips comments **heuristically — it may miss sensitive content**, and the log header says so. Filenames, sheet and column names are never redacted. SQL is rendered in fenced blocks whose fence is longer than any backtick run inside; filenames are Markdown-escaped. Audit DB size cap: `AUDIT_DB_MAX_BYTES`; at cap, mutations are refused (`LIMIT_EXCEEDED`).

## 12. Import pipeline

### 12.1 Two steps
`POST …/files` stores the original (stream → hash → format check → `file_NNN`). `POST …/files/{id}/import` parses it. Statuses: `uploaded` → `imported` | `import_failed` (retry allowed); `imported` files cannot be re-imported (use the duplicate path).

### 12.2 Child process
Import runs in a child (`python importer.py` with a JSON job file) with `RLIMIT_AS` = `CHILD_MEM_LIMIT`, wall limit `IMPORT_TIMEOUT_S`, `PR_SET_PDEATHSIG` so it dies with the parent. The child receives `existing_table_names` and `remaining_table_slots`, writes `staging/staging.db` and `staging/report.json`, and never touches the workspace databases.

### 12.3 Preflight (before full parse)
Format by extension **and** magic: ZIP (`PK`) with expected parts for XLSX/ODS; OLE2 (`D0CF11E0`) for XLS; strict decode check for CSV. Reject: encrypted/password-protected files, extensions other than `.xlsx .xls .csv .ods`. ZIP guards: entry count, total uncompressed ≤ `ZIP_MAX_UNCOMPRESSED`, ratio ≤ `ZIP_MAX_RATIO`. Dimension tags are advisory (can lie); the child limits are the real defense.

### 12.4 Reading and typing
- **Readers:** calamine for XLSX/XLS/ODS (cached values only; formulas never evaluated); `csv` for CSV (two passes: sniff delimiter/encoding on the first 64 KB, then full-column inference). Encoding: UTF-8-sig, then cp1252 with an `ENCODING_FALLBACK` warning.
- **Header:** `header_row` (1-based, default 1; `null` = no header). Rows above are discarded with a count warning.
- **Limits (reject whole file, never truncate):** data rows per sheet > 100,000; columns per sheet > `MAX_COLUMNS_PER_SHEET`; cells per sheet > `MAX_CELLS_PER_SHEET`; total tables across the workspace > 25.
- **Empty sheets:** skipped with `EMPTY_SHEET_SKIPPED`.
- **Hidden sheets:** imported; `hidden_state` stored. If a reader cannot report visibility for a format, state is stored as `visible` with a `HIDDEN_STATE_UNKNOWN` warning **[G8]**.
- **Inference (spreadsheets):** over the **full column**; any type conflict → `text` + `TYPE_FALLBACK_TEXT`. Booleans stored 0/1. Dates/datetimes/times stored as ISO-8601 text (`YYYY-MM-DD`, `YYYY-MM-DDTHH:MM:SS`, `HH:MM:SS`, naive) with a logical type. `integer` only for whole values within ±(2^53−1); larger whole numbers → `text` + `LARGE_INTEGER_AS_TEXT`. 1900/1904 epoch and the 1900 leap-year bug are fixture cases **[G4]**.
- **Inference (CSV):** `integer`/`real` only when the string round-trips (no leading zeros except `0`, no leading `+`, no thousands separators, ≤ 15 significant digits); **no** bool/date inference (stays text). `all_text` option forces text everywhere.
- **Formulas:** cached values only. Error cells (`#N/A`, `#DIV/0!` …) → `NULL` + `CELL_ERROR_VALUE`. Formula with no cached value → `NULL` + `FORMULA_NO_CACHED_VALUE` **only if detectable**; if calamine cannot distinguish this from a blank cell **[G7]**, every spreadsheet import carries the notice `FORMULA_CACHE_UNVERIFIABLE`. Reports never claim detection that was not proven.
- **Naming:** table = sanitized sheet name (CSV: sanitized file stem). Rule: replace non `[A-Za-z0-9_]` with `_`, collapse repeats, prefix `t_` if it starts with a digit or is empty, never start with `_sheetsql_` or `sqlite_`, SQL reserved words get a trailing `_`, max 64 chars, case-insensitive uniqueness, collisions suffixed `_2`, `_3`. Columns follow the same rules; blank headers → `col_N`; duplicates suffixed. Original names/headers are kept in the registry and shown in the report (`TABLE_RENAMED`, `HEADER_RENAMED`).
- Merged cells and hidden rows/columns: warn only if the reader exposes them.

### 12.5 Merge (engine, exclusive)
1. Append `import_intent`.
2. Child produces staging (outside the lock).
3. Verify `source.db` seal; mark writable; one transaction: create tables, copy rows, write registry rows; commit; recompute SHA-256; mark `0400`.
4. One transaction on `working.db` (source attached read-only on an **engine** connection): create **only the new** tables, copy rows, stamp `applied_seq`; commit. **Existing `working.db` tables are not read, rewritten or dropped.**
5. Append `import_outcome` including `source_sha256_after`; delete staging.
Crash points between 3 and 5 are handled in §11.4. Per-file atomicity: all sheets of one file commit together or not at all.

## 13. Export pipeline

- Runs in a **child process** (`exporter.py`) with the same limits, reading `working.db` read-only in one read transaction (consistent snapshot). It writes to `exports/<export_id>/.partial` and renames on completion. `working.db` is never opened for write.
- **Scopes:** `per_file` (one workbook per selected original file, tables that originated in that file), `combined` (one workbook, tables from the selected files), `table` (single table; the only scope allowed for CSV). XLSX supports `per_file`, `combined`, `table`.
- **Order and headers:** rows `ORDER BY rowid`; header = `original_header` (fallback to SQL name + `HEADER_BLANK_REPLACED` warning); column order from the registry.
- **Typing from logical types:** date/datetime/time → real Excel date cells with a fixed format if the value still parses as ISO, else text + `DATE_UNPARSEABLE` (count); bool → Excel boolean if 0/1, else as-is + `TYPE_FALLBACK`; integer/real → numbers, non-numeric text left as text + `TYPE_FALLBACK`; text → **explicit string writes only** (never the generic write that turns `=…` into formulas); NULL → blank.
- **Excel limits:** sheet names ≤ 31 chars, forbidden `[]:*?/\`, case-insensitive unique (falls back to table name, then numeric suffix; `SHEET_RENAMED`); cells > 32,767 chars truncated + `CELL_TRUNCATED` (counts and ≤ 10 examples as table/column/rowid); integers beyond ±(2^53−1) written as text + `LARGE_INTEGER_AS_TEXT`; > 1,048,575 data rows → `EXPORT_FAILED` with hint to use CSV.
- **Hidden sheets:** `hidden`/`very_hidden` → hidden. `very_hidden` degrades to `hidden` with `VERY_HIDDEN_DEGRADED` unless **[G8]** shows otherwise. The active/first sheet cannot be hidden: choose the first visible sheet as active; if all are hidden, force one visible + `HIDDEN_FORCED_VISIBLE`.
- **Names:** per-file `<stem>_modified.xlsx`; combined `sheetsql_combined_modified.xlsx`; CSV `<stem>_<table>_modified.csv`. Numeric suffix on collision; filenames sanitized for path separators/control chars.
- **CSV defaults:** UTF-8 **with BOM**, delimiter `,`, CRLF, booleans `TRUE`/`FALSE`, NULL empty, dates ISO. Options: delimiter (`,` `;` tab), BOM, boolean format (`TRUE/FALSE` or `1/0`), `sanitize_formulas` (default **off**; prefixes a `'` to cells beginning with `= + - @`; alters data).
- **Always-on warning** `NORMALIZED_WORKBOOK`, plus `FORMULAS_STATIC`, `STYLES_AND_MERGES_NOT_PRESERVED`. Warnings are returned with the export metadata **before** download.
- Exports reflect `audit_seq_reflected`; the metadata reports `stale: true` once `workspace_rev` has advanced. Artifacts expire after `EXPORT_TTL_S` (1 h) or at workspace deletion; expired → `410 EXPORT_EXPIRED`.
- Writer choice and ODS/XLS: ODS/XLS export are **not** offered in V1 (UI does not list them).

## 14. Downloads (three independent categories)

| # | Download | Source | Guarantees |
|---|---|---|---|
| 1 | **Original** — `GET …/files/{id}/original` | `originals/file_NNN` | Two-pass: hash is verified **before** any byte is sent; mismatch → `ORIGINAL_CORRUPTED`, no body. Original filename and extension in `Content-Disposition` (RFC 5987). Header `X-Content-SHA256`. Each file separately. Never regenerated from SQLite. |
| 2 | **Log** — `GET …/log.md[?redact=true]` | `audit.db` render | Always available (even after import/export failures and in recovered state). |
| 3 | **Modified** — `GET …/exports/{export_id}/artifacts/{artifact_id}` | `exports/` | Created by `POST …/exports` after warnings are shown; independent of 1 and 2. |

Browser downloads use `fetch` + `Blob` (header auth precludes plain links). 25 MiB is well within browser memory; verify on iOS later (out of V1 scope).

## 15. Frontend

- **State machine** (`state.js`): `offline` → `needs_token` → `no_workspace` → `active` | `recovered`. Local mode polls `/health` every 5 s; on failure → `offline` with "engine not running — start it in WSL (see README)". Shell mode is permanently `offline` and makes no requests.
- **Token:** owner pastes the token read from the token file; stored in `sessionStorage` under `sheetsql.v1.token`; sent only in `Authorization: Bearer`. Never in URLs, never logged. 401 → `needs_token`.
- **Bootstrap (refresh-safe):** health → `GET /workspaces` → `GET /workspaces/{id}` → render.
- **UI regions:** upload/files (import, report, duplicate confirmation); tables/schema; SQL editor (`<textarea>`) with Run, where `WRITE_REQUIRES_EXECUTE` triggers a confirm dialog ("This modifies working data") that re-sends to `/execute`; results grid (≤ 1,000 rows; `NULL` styled; `$int`/`$blob`/`$real` markers rendered); activity panel (`/log`); **Downloads** panel with three visually distinct sections; Reset (confirm); Shutdown (dialog listing downloads, stating deletion is irreversible); recovery banner.
- **Rules:** `textContent` only; no `innerHTML`; no inline scripts/handlers; all asset URLs relative; all `localStorage`/`sessionStorage` keys namespaced `sheetsql.v1.*`.
- **CSP (`<meta>` in `index.html`, since Pages cannot set headers):** `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'`. The local engine additionally sends the same policy as a response header plus `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`.

## 16. Security and threat model

| Threat | Mitigation | Residual / status |
|---|---|---|
| Malicious website calls localhost | Token in `Authorization` header (non-simple → preflight, and there is no CORS), `Origin` must match on non-GET and when present, `Sec-Fetch-Site ∈ {same-origin, none}` if present | **[G11]** |
| DNS rebinding | `Host` allowlist: `127.0.0.1:<port>`, `localhost:<port>` | **[G11]** |
| LAN/other-device access | Bind `127.0.0.1` only | WSL2 forwarding behavior unverified **[G11]** |
| Token theft/XSS | `textContent`, strict CSP, token in `sessionStorage` (no cookies), constant-time compare, `0600` file, never logged/in URL | Same-origin XSS is still fatal; hence CSP + no-`innerHTML` rule |
| Hostile spreadsheet | ZIP/XML-bomb guards, child memory/time limits, magic-byte checks, no macro execution, formulas never evaluated | Reader bugs in native code are contained by the child, not eliminated |
| Filename abuse | Client filename never used on disk; sanitized for metadata/headers; path chars removed | |
| SQL accidents | Default-deny authorizer, structural `src` isolation, read/write paths, self-test | Not a sandbox against an adversarial SQL author |
| Identifier injection | Sanitize + quote; URL table names validated against registry | |
| Export formula injection | Explicit string writes (XLSX); optional CSV sanitization | CSV opened in Excel is the owner's risk unless sanitization is on |
| Resource exhaustion | SQLite limits, timeouts, `max_page_count`, quotas, single upload/import, child limits | SQLite has no hard memory cap; heap-limit PRAGMAs unverified **[G5]** |
| Data at rest | Ext4 permissions `0700/0600/0400`, outside repo | Same-user processes, Windows-side access, VHDX remnants out of scope |
| Public repo leakage | `.gitignore`, synthetic fixtures only, no tokens/config in repo | Everything under `SheetSQL/` (incl. `engine/`, docs) is publicly served by Pages |
| Remote access | Not in V1 | Deferred entirely |

## 17. Deployment (GitHub Pages)

Policy: change **nothing** outside `SheetSQL/`. No edits to root `index.html`, `CNAME`, workflows, root `.gitignore`, Pages settings or DNS unless a concrete necessity is identified in step 2/3 below and recorded as a DECISIONS entry approved by the owner.

**Read-only inspection checklist** (results recorded in `DECISIONS.md` §Gates; all currently **UNVERIFIED**):
1. Repo Settings → Pages: record source (branch + folder, or GitHub Actions), custom domain, HTTPS enforcement. Do not change anything.
2. If the source is a branch **folder** (e.g. `/docs`), a root `SheetSQL/` will not be published — stop and report.
3. `.github/workflows/` and the Actions tab: a run named "pages build and deployment" = default branch flow; a custom workflow = inspect whether it copies/whitelists `SheetSQL/`.
4. Root files: `_config.yml`, `Gemfile`, `.nojekyll`, `CNAME`. If Jekyll applies, note `include/exclude`, front-matter processing, underscore-prefixed paths, and that `.md` files may be converted to HTML.
5. DNS at GoDaddy: view only.
6. Baseline: record git tree hash of everything outside `SheetSQL/`; fetch headers and content hashes of key root URLs.
7. Add only `SheetSQL/probe.txt`. Verify: `git diff --stat` touches only `SheetSQL/`; Pages build succeeds; `https://setfop.in/SheetSQL/probe.txt` served (exact-case path, allow ~10 min CDN lag); root hashes unchanged. Remove the probe afterward.
8. Observe: which `SheetSQL/` files are publicly served (`engine/*.py`, `*.md`), whether JS modules load with correct MIME types, and relative-path behavior.

**Pages-side constraints:** all URLs relative; paths case-sensitive (`/SheetSQL/`); GitHub Pages limits (~1 GB site, build-rate limits) apply; no secrets or real data may ever be committed.

## 18. Limits (all in `config.py`; provisional until benchmarks)

| Name | Default |
|---|---|
| `MAX_UPLOAD_BYTES` | 26,214,400 (25 MiB) |
| `MAX_ROWS_PER_SHEET` | 100,000 data rows |
| `MAX_TABLES` | 25 (workspace total) |
| `MAX_FILES` | 25 |
| `MAX_COLUMNS_PER_SHEET` | 500 |
| `MAX_CELLS_PER_SHEET` | 5,000,000 |
| `MAX_DISPLAY_ROWS` | 1,000 |
| `MAX_RESULT_BYTES` | 5 MiB |
| `MAX_SQL_CHARS` | 100,000 |
| `QUERY_TIMEOUT_S` / `EXECUTE_TIMEOUT_S` | 30 / 60 |
| `IMPORT_TIMEOUT_S` / `EXPORT_TIMEOUT_S` | 300 / 300 |
| `CHILD_MEM_LIMIT` | 2 GiB |
| `ZIP_MAX_UNCOMPRESSED` / `ZIP_MAX_RATIO` / `ZIP_MAX_ENTRIES` | 512 MiB / 100 / 10,000 |
| `WORKSPACE_DISK_QUOTA` | 2 GiB |
| `WORKING_DB_MAX_BYTES` (→ `max_page_count`) | 1 GiB |
| `AUDIT_DB_MAX_BYTES` | 100 MiB |
| `EXPORT_TTL_S` | 3,600 |
| `BUSY_WAIT_S` | 5 |
| Concurrent imports | 1 |

Numeric limits may be overridden with `SHEETSQL_LIMIT_<NAME>`; effective values are recorded in `session_started`. Final hard limits are set at ~70% of the largest size that passes BENCHMARKS **[G10]**.

Environment variables: `SHEETSQL_PORT` (8765), `SHEETSQL_DATA_DIR`, `SHEETSQL_CONFIG_DIR`, `SHEETSQL_TEST_MODE`, `SHEETSQL_FAULT`.

## 19. Errors and observability

- One envelope for every error (`code`, `message`, `detail`, `position`, `audit_seq`); codes and HTTP statuses are in `API_CONTRACT.md`. Bad SQL is a 4xx, never a 500. Unhandled exceptions return `INTERNAL_ERROR` without stack traces and are logged without data values.
- Application logs: operational only (startup, shutdown, errors, timings). Never cell values, results, tokens or SQL literals.
- **Fault injection:** `config.fault_point(name)` is a no-op unless `SHEETSQL_TEST_MODE=1` **and** `SHEETSQL_FAULT=<name>`, in which case it terminates the process with `os._exit(137)`. It is the only test hook; reviewers must confirm it is inert otherwise.

## 20. Verification status

Everything below is **UNVERIFIED** until the named tests pass and the result is recorded in `DECISIONS.md`.

| Gate | Topic | Test |
|---|---|---|
| G1 | Pages publish mechanism | TEST_PLAN §T-DEP |
| G2 | `SheetSQL/` published; root untouched | §T-DEP |
| G3 | Relative paths, Jekyll, MIME types | §T-DEP |
| G4 | Readers on ugly fixtures, all four formats | §T-IMP, spike S-1 |
| G5 | Authorizer matrix, VACUUM, versions, limits | §T-SQL |
| G6 | Audit crash recovery | §T-AUD |
| G7 | Formula cached-value behavior and detection | §T-IMP |
| G8 | Hidden-sheet import and export | §T-IMP, §T-EXP |
| G9 | Original SHA-256 preservation | §T-ORIG |
| G10 | WSL benchmarks → final limits | `BENCHMARKS.md` |
| G11 | Shutdown, unclean exit, LAN refusal | §T-LIFE, §T-SEC |
| G12 | Per-file and combined export, round trip | §T-EXP |
