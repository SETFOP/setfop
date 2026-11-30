
# SheetSQL by SETFOP — TEST_PLAN_DRAFT (V1)

| | |
|---|---|
| Spec basis | ARCHITECTURE.md (V1 frozen, rev 1, 2026-11-30) + API_CONTRACT.md (v1 frozen, rev 1, 2026-11-30) |
| Status | Draft only. No TEST_PLAN.md exists yet. Contract-conformance tests (§T-API) and gate tests are not yet written or run. |
| Authority | This draft derives exclusively from the two attached documents. It does not invent endpoints, error codes, behaviors, or limits. |
| Verification note | Items marked **[G#]** in ARCHITECTURE §20 remain UNVERIFIED until the corresponding tests pass and results are recorded in DECISIONS.md. |

---

## Conventions used in this draft

- **Test ID** format: `T-<AREA>-<NN>` (e.g. `T-LIFE-01`).
- **Requirement** cites the controlling section(s). Prefer the more specific document when both apply.
- **Explicit** = stated requirement. **QA suggestion** = additional adversarial coverage that follows from the stated invariants/threat model but is not itself a numbered requirement.
- Priority: Critical (invariants, data loss, security boundaries), High (core happy-path + primary failure modes), Medium (edge cases, recovery, observability), Low (cosmetic / future-proofing).
- Preconditions assume a clean engine start unless recovery is under test.
- All mutating tests that can leave state must note cleanup or use disposable workspaces where the contract permits (`replace: true`).

---

## 1. Workspace lifecycle

### T-LIFE-01 — Create first workspace
- **Requirement**: API_CONTRACT §2.3; ARCHITECTURE §8.1, §7 (empty DBs)
- **Preconditions**: Engine running, no workspace exists, valid owner token.
- **Test action**: `POST /api/v1/workspaces` with body `{}` or `{"replace": false}`.
- **Expected result**: `201` with workspace object (`state: "active"`, empty `files`, `workspace_rev: 0` or equivalent, limits and engine versions present). Three DBs created under the workspace directory.
- **Priority**: Critical

### T-LIFE-02 — Reject second workspace without replace
- **Requirement**: API_CONTRACT §2.3 (`WORKSPACE_EXISTS`); ARCHITECTURE I-13
- **Preconditions**: One active workspace exists.
- **Test action**: `POST /api/v1/workspaces` with `{"replace": false}` (or omitted).
- **Expected result**: `409 WORKSPACE_EXISTS`. Existing workspace untouched.
- **Priority**: Critical

### T-LIFE-03 — Replace existing workspace
- **Requirement**: API_CONTRACT §2.3
- **Preconditions**: Workspace with at least one uploaded/imported file exists.
- **Test action**: `POST /api/v1/workspaces` with `{"replace": true}`.
- **Expected result**: `201` new workspace object; previous originals, DBs, staging, exports deleted.
- **Priority**: High

### T-LIFE-04 — List workspaces (0 or 1)
- **Requirement**: API_CONTRACT §2.2
- **Preconditions**: None / after create / after delete.
- **Test action**: `GET /api/v1/workspaces`.
- **Expected result**: `{"workspaces": []}` or single-element array matching the current workspace.
- **Priority**: High

### T-LIFE-05 — Get workspace details
- **Requirement**: API_CONTRACT §2.4, §3.1
- **Preconditions**: Known `workspace_id`.
- **Test action**: `GET /api/v1/workspaces/{id}`.
- **Expected result**: Full workspace object including `state`, `files`, `limits`, `engine`.
- **Priority**: High

### T-LIFE-06 — Delete workspace requires confirmation
- **Requirement**: API_CONTRACT §2.5
- **Preconditions**: Workspace exists.
- **Test action**: `DELETE /api/v1/workspaces/{id}` without `confirm=true`.
- **Expected result**: `400 CONFIRMATION_REQUIRED`. Workspace remains.
- **Priority**: High

### T-LIFE-07 — Delete / discard workspace
- **Requirement**: API_CONTRACT §2.5; ARCHITECTURE §8.5
- **Preconditions**: Workspace with originals and DBs.
- **Test action**: `DELETE /api/v1/workspaces/{id}?confirm=true`.
- **Expected result**: `200 {"deleted": true}`; directory tree under `workspaces/<id>/` gone; token and lock outside workspace preserved.
- **Priority**: Critical

### T-LIFE-08 — Graceful shutdown via API deletes workspace
- **Requirement**: API_CONTRACT §2.21; ARCHITECTURE §8.4
- **Preconditions**: Active workspace, files present.
- **Test action**: `POST /shutdown` (root-level, not under `/api/v1`) with `{"confirm": true}`.
- **Expected result**: `202 {"status": "shutting_down", "deleting_workspace": true}`; subsequent requests fail; workspace directory removed; lock released.
- **Priority**: Critical

### T-LIFE-09 — Recovered state after unclean termination
- **Requirement**: ARCHITECTURE §8.1, §8.2 step 7, §8.3 (SIGKILL etc.)
- **Preconditions**: Workspace with pending or committed work; force-kill engine (SIGKILL / `wsl --terminate` equivalent).
- **Test action**: Restart engine; `GET /workspaces` / `GET /workspaces/{id}`.
- **Expected result**: `state: "recovered"`; `recovery` object present with integrity results; mutations return `409 RECOVERY_REQUIRED` until resume.
- **Priority**: Critical
- **Note**: Exact process-kill mechanism is environment-specific; treat as **[G11]**.

### T-LIFE-10 — Resume recovered workspace
- **Requirement**: API_CONTRACT §2.6; ARCHITECTURE §8.1
- **Preconditions**: `state = recovered`, integrity checks passed.
- **Test action**: `POST /api/v1/workspaces/{id}/resume`.
- **Expected result**: `200` workspace object with `state: "active"`; mutations thereafter succeed.
- **Priority**: Critical

### T-LIFE-11 — Resume refused on integrity failure
- **Requirement**: API_CONTRACT §2.6; ARCHITECTURE §8.1
- **Preconditions**: Recovered workspace where a `quick_check` or seal failed (must be induced).
- **Test action**: `POST …/resume`.
- **Expected result**: `500 INTEGRITY_ERROR`; only originals + log (if audit intact) + discard remain available.
- **Priority**: Critical
- **Note**: Induction of integrity failure is an implementation/fixture concern; currently untestable without controlled corruption helpers.

### T-LIFE-12 — Mutations blocked while recovered
- **Requirement**: API_CONTRACT §1 (Recovered state); ARCHITECTURE §8.1
- **Preconditions**: `state = recovered`.
- **Test action**: Attempt upload, import, execute, reset.
- **Expected result**: Each returns `409 RECOVERY_REQUIRED`.
- **Priority**: Critical

### T-LIFE-13 — Browser refresh / tab close does not delete workspace
- **Requirement**: ARCHITECTURE §8.3
- **Preconditions**: Active workspace, token in `sessionStorage`.
- **Test action**: Refresh page or close/reopen tab (token lost on tab close).
- **Expected result**: Workspace still present via `GET /workspaces`; after re-paste of token the UI can resume.
- **Priority**: High

---

## 2. Spreadsheet upload and import

### T-IMP-01 — Upload accepted file (XLSX/CSV)
- **Requirement**: API_CONTRACT §2.8; ARCHITECTURE §12.1, I-1
- **Preconditions**: Active workspace, under file/table limits.
- **Test action**: `POST …/files` with raw bytes, `filename` query param, correct magic/extension.
- **Expected result**: `201` with `file_id`, `sha256`, `status: "uploaded"`, `tables: []`. Original stored `0400`, meta sidecar written once.
- **Priority**: Critical

### T-IMP-02 — Reject oversized upload
- **Requirement**: API_CONTRACT §2.8 (`PAYLOAD_TOO_LARGE`); ARCHITECTURE §18 `MAX_UPLOAD_BYTES`
- **Preconditions**: Stream larger than limit.
- **Test action**: Stream upload exceeding `MAX_UPLOAD_BYTES` (does not trust Content-Length).
- **Expected result**: `413`; partial data discarded; no file_id created.
- **Priority**: Critical

### T-IMP-03 — Unsupported format on upload vs encrypted file on import
- **Requirement**: API_CONTRACT §2.8 (`UNSUPPORTED_FORMAT`), §2.9 (`IMPORT_FAILED` / `ENCRYPTED_FILE`); ARCHITECTURE §12.3
- **Preconditions**: (a) File whose extension/magic is not one of `.xlsx .xls .csv .ods`; (b) password-protected / encrypted spreadsheet that passes initial format checks sufficiently to be stored.
- **Test action**: (a) Upload the unsupported file; (b) Upload then import the encrypted file.
- **Expected result**: (a) Upload returns `415 UNSUPPORTED_FORMAT`. (b) Import returns `422 IMPORT_FAILED` with `detail.reason` including `ENCRYPTED_FILE` (or equivalent stated reason); original remains downloadable; status becomes `import_failed`.
- **Priority**: High
- **Note**: API_CONTRACT lists encrypted under both upload (`415`) and import failure reasons. This test distinguishes the two paths as they appear in the contract; exact detection stage is implementation-dependent within the stated codes.

### T-IMP-04 — Duplicate SHA-256 handling
- **Requirement**: API_CONTRACT §2.8 (`DUPLICATE_FILE`); ARCHITECTURE §8.3
- **Preconditions**: Identical content already uploaded.
- **Test action**: Upload same bytes without `confirm_duplicate=true`; then with flag.
- **Expected result**: First attempt `409 DUPLICATE_FILE` + `detail.existing_file_id`; with confirm a new `file_id` is created (tables later get numeric suffixes).
- **Priority**: High

### T-IMP-05 — Import happy path
- **Requirement**: API_CONTRACT §2.9; ARCHITECTURE §12.4–12.5
- **Preconditions**: File in `uploaded` status.
- **Test action**: `POST …/files/{file_id}/import` with default options.
- **Expected result**: `200` with `status: "imported"`, sheet→table mapping, columns with logical/sqlite types, warnings array, `workspace_rev` advanced, audit events.
- **Priority**: Critical

### T-IMP-06 — Re-import of already-imported file rejected
- **Requirement**: API_CONTRACT §2.9 (`ALREADY_IMPORTED`)
- **Preconditions**: File status `imported`.
- **Test action**: Call import again.
- **Expected result**: `409 ALREADY_IMPORTED`.
- **Priority**: High

### T-IMP-07 — Import failure leaves original downloadable and status import_failed
- **Requirement**: API_CONTRACT §2.9; ARCHITECTURE §8.3, §12.5
- **Preconditions**: File that will fail parse (e.g. limit exceeded or malformed).
- **Test action**: Import.
- **Expected result**: `422 IMPORT_FAILED` or `LIMIT_EXCEEDED`; original still downloadable; status becomes `import_failed`; retry allowed with different options.
- **Priority**: Critical

### T-IMP-08 — Header-row and all_text options
- **Requirement**: API_CONTRACT §2.9 body; ARCHITECTURE §12.4
- **Preconditions**: Spreadsheet/CSV with non-default header location or mixed types.
- **Test action**: Import with `header_row: null` / non-1 and `all_text: true`.
- **Expected result**: Correct row discard warning, all columns typed text when requested.
- **Priority**: High

### T-IMP-09 — Empty / hidden sheets
- **Requirement**: ARCHITECTURE §12.4 (`EMPTY_SHEET_SKIPPED`, `HIDDEN_SHEET_IMPORTED`, `HIDDEN_STATE_UNKNOWN`)
- **Preconditions**: Workbook containing empty and hidden sheets.
- **Test action**: Import.
- **Expected result**: Empty sheets skipped with warning; hidden sheets imported with recorded `hidden_state` (or `visible` + `HIDDEN_STATE_UNKNOWN` if reader cannot report).
- **Priority**: Medium
- **Note**: Visibility reporting depends on reader capability **[G8]**.

### T-IMP-10 — Formula and error-cell handling
- **Requirement**: ARCHITECTURE §12.4, I-7; warning codes in API_CONTRACT §2.9
- **Preconditions**: Spreadsheet with cached formula values, error cells (`#N/A` etc.), possibly uncached formulas.
- **Test action**: Import.
- **Expected result**: Cached values used; error cells → NULL + `CELL_ERROR_VALUE`; uncached → NULL + `FORMULA_NO_CACHED_VALUE` only if detectable, else `FORMULA_CACHE_UNVERIFIABLE` notice. Formulas never evaluated.
- **Priority**: Critical
- **Note**: Detection capability is gated **[G7]**.

### T-IMP-11 — Naming sanitization and collisions
- **Requirement**: ARCHITECTURE §12.4
- **Preconditions**: Sheets/columns with reserved words, leading digits, duplicates, special characters.
- **Test action**: Import.
- **Expected result**: Sanitized names (`t_` prefix, trailing `_`, `_2` suffixes), original names preserved in registry/report, `TABLE_RENAMED` / `HEADER_RENAMED` warnings.
- **Priority**: High

### T-IMP-12 — Dimension / cell limits rejected whole-file
- **Requirement**: ARCHITECTURE §12.4, §18; API_CONTRACT `LIMIT_EXCEEDED`
- **Preconditions**: Sheet exceeding `MAX_ROWS_PER_SHEET`, `MAX_COLUMNS_PER_SHEET`, `MAX_CELLS_PER_SHEET`, or workspace table/file caps.
- **Test action**: Import.
- **Expected result**: `422 LIMIT_EXCEEDED` with `detail` naming the limit; no partial tables committed.
- **Priority**: Critical

### T-IMP-13 — Child-process isolation (memory / time)
- **Requirement**: ARCHITECTURE §12.2
- **Preconditions**: Pathologically large or slow file (within upload limit).
- **Test action**: Import.
- **Expected result**: Child terminated by `RLIMIT_AS` / wall timeout; `IMPORT_FAILED` with appropriate reason (`CHILD_MEMORY_LIMIT` / `CHILD_TIMEOUT`); parent workspace DBs untouched.
- **Priority**: High
- **Note**: Exact resource numbers are provisional until BENCHMARKS **[G10]**.

### T-IMP-14 — Additional import after edits does not touch existing working tables
- **Requirement**: ARCHITECTURE §8.3, §12.5 step 4
- **Preconditions**: Workspace with prior import + subsequent writes on those tables; new file uploaded.
- **Test action**: Import second file.
- **Expected result**: New tables appear in both DBs; existing `working.db` tables unchanged (row counts, data).
- **Priority**: Critical

---

## 3. SQL read / write operations

### T-SQL-01 — Query happy path (working tables)
- **Requirement**: API_CONTRACT §2.14, §1.4
- **Preconditions**: Imported table(s).
- **Test action**: `POST …/query` with valid SELECT, optional limit ≤ 1000.
- **Expected result**: `200` result-set shape; `tables_read` populated; `audit_seq` present; truncation flags correct.
- **Priority**: Critical

### T-SQL-02 — Query against source baseline via `src.`
- **Requirement**: API_CONTRACT §2.14; ARCHITECTURE §10.1
- **Preconditions**: Imported tables; some rows modified in working.
- **Test action**: `SELECT … FROM src.<table>`.
- **Expected result**: Baseline data returned; working modifications invisible.
- **Priority**: High

### T-SQL-03 — Write statement on /query rejected
- **Requirement**: API_CONTRACT §2.14 (`WRITE_REQUIRES_EXECUTE`); ARCHITECTURE §10.2
- **Preconditions**: Registered table.
- **Test action**: `POST …/query` with INSERT/UPDATE/DELETE.
- **Expected result**: `409 WRITE_REQUIRES_EXECUTE`; nothing applied; logged.
- **Priority**: Critical

### T-SQL-04 — Execute happy path
- **Requirement**: API_CONTRACT §2.15; ARCHITECTURE §11.3
- **Preconditions**: Registered table.
- **Test action**: `POST …/execute` with INSERT/UPDATE/DELETE.
- **Expected result**: `200` with `status: "committed"`, `rows_affected`, `tables_written`, `audit_seq`, advanced `workspace_rev`. Change visible on subsequent query.
- **Priority**: Critical

### T-SQL-05 — Non-write statement on /execute rejected
- **Requirement**: API_CONTRACT §2.15 (`NOT_A_WRITE_STATEMENT`)
- **Preconditions**: None.
- **Test action**: `POST …/execute` with SELECT / EXPLAIN etc.
- **Expected result**: `400 NOT_A_WRITE_STATEMENT`; rolled back; logged.
- **Priority**: High

### T-SQL-06 — SQL error is 4xx, nothing applied
- **Requirement**: API_CONTRACT §1.2 (`SQL_ERROR`); ARCHITECTURE §19
- **Preconditions**: Valid connection.
- **Test action**: Syntax error, unknown table/column, constraint violation.
- **Expected result**: `400 SQL_ERROR`; no data change; `audit_seq` of the attempt present; message truncated ≤ 500 chars, no cell values.
- **Priority**: Critical

### T-SQL-07 — Preview endpoint
- **Requirement**: API_CONTRACT §2.13
- **Preconditions**: Imported table.
- **Test action**: `GET …/tables/{table}/preview?limit=…&offset=…&source=false|true`.
- **Expected result**: Result-set ordered by `rowid`; limit ≤ 1000 enforced; `source=true` reads baseline.
- **Priority**: High

### T-SQL-08 — Tables list reflects registry
- **Requirement**: API_CONTRACT §2.12; ARCHITECTURE §7.1
- **Preconditions**: One or more imported files.
- **Test action**: `GET …/tables`.
- **Expected result**: All registered tables with `file_id`, sheet metadata, column descriptors, `rows_source` / `rows_working`.
- **Priority**: High

### T-SQL-09 — One statement only
- **Requirement**: ARCHITECTURE §10.4
- **Preconditions**: None.
- **Test action**: Multi-statement SQL on /query or /execute.
- **Expected result**: Rejected (Python sqlite3 behavior confirmed by test).
- **Priority**: High

### T-SQL-10 — RETURNING output discarded
- **Requirement**: ARCHITECTURE §10.4; API_CONTRACT §2.15
- **Preconditions**: Table supporting RETURNING.
- **Test action**: `INSERT … RETURNING *` (or equivalent) on /execute.
- **Expected result**: `rows_affected` from `total_changes` delta; no result rows returned.
- **Priority**: Medium

---

## 4. SQL security restrictions

### T-SEC-01 — Authorizer default-deny (DDL)
- **Requirement**: ARCHITECTURE §10.2, I-9
- **Preconditions**: Write or read connection.
- **Test action**: Attempt CREATE/DROP/ALTER/INDEX/TRIGGER/VIEW (including TEMP) on /query and /execute.
- **Expected result**: `403 STATEMENT_DENIED` (or equivalent denial); nothing applied. Startup self-test must have passed **[G5]**.
- **Priority**: Critical

### T-SEC-02 — ATTACH / DETACH / PRAGMA denied
- **Requirement**: ARCHITECTURE §10.2, §10.3
- **Preconditions**: None.
- **Test action**: Statements containing ATTACH, DETACH, PRAGMA on both paths.
- **Expected result**: Denied (authorizer + first-token backstop on /execute).
- **Priority**: Critical

### T-SEC-03 — VACUUM refused
- **Requirement**: ARCHITECTURE §10.3 **[G5]**
- **Preconditions**: Write path inside engine-issued BEGIN IMMEDIATE.
- **Test action**: VACUUM / VACUUM INTO.
- **Expected result**: Refused; no new files created; source/audit untouched. Must be verified on real WSL build.
- **Priority**: Critical

### T-SEC-04 — Unregistered objects unreadable
- **Requirement**: ARCHITECTURE §10.2 (registry allowlist on READ)
- **Preconditions**: Working DB containing `_sheetsql_*`, `sqlite_master`, etc.
- **Test action**: SELECT from those objects on read path.
- **Expected result**: Denied / not visible. Schema only via `/tables`.
- **Priority**: Critical

### T-SEC-05 — Write path cannot see `src`
- **Requirement**: ARCHITECTURE §10.1
- **Preconditions**: None.
- **Test action**: On /execute, reference `src.<table>`.
- **Expected result**: Name-resolution failure and/or authorizer denial.
- **Priority**: Critical

### T-SEC-06 — load_extension and dangerous functions denied
- **Requirement**: ARCHITECTURE §10.2, §10.4
- **Preconditions**: None.
- **Test action**: Statements invoking `load_extension`, `fts3_tokenizer`, etc.
- **Expected result**: Denied.
- **Priority**: Critical

### T-SEC-07 — Authorizer ENGINE mode isolation
- **Requirement**: ARCHITECTURE §10.2 (ENGINE mode flag); **[T-SQL-40]** referenced
- **Preconditions**: Execute path.
- **Test action**: Verify that only the `_sheetsql_state` update is permitted under ENGINE mode and that mode is reset after the try/finally.
- **Expected result**: Mode never left elevated; tests confirm reset.
- **Priority**: Critical
- **Note**: Exact internal observation method is an implementation detail; currently partially untestable from the public API alone.

### T-SEC-08 — Startup authorizer self-test
- **Requirement**: ARCHITECTURE §10.5, §8.2 step 6
- **Preconditions**: Fresh start.
- **Test action**: Start engine after any Ubuntu/Python/SQLite change; observe refusal on unexpected success of the dangerous-statement matrix.
- **Expected result**: Engine refuses to start if any unexpected success occurs.
- **Priority**: Critical
- **Note**: Requires controlled self-test harness; **[G5]**.

---

## 5. Audit logging and crash recovery

### T-AUD-01 — Intent-before-mutation (I-5)
- **Requirement**: ARCHITECTURE I-5, §11.1, §11.3
- **Preconditions**: Ability to force audit-append failure (fault injection or full disk).
- **Test action**: Attempt execute/import/reset while audit append is made to fail.
- **Expected result**: Operation refused (`AUDIT_UNAVAILABLE`); no change to working/source.
- **Priority**: Critical
- **Note**: Fault injection via `SHEETSQL_FAULT` is documented; otherwise untestable without test hooks.

### T-AUD-02 — Working mutation and applied_seq commit in the same transaction (I-6)
- **Requirement**: ARCHITECTURE I-6, §11.3
- **Preconditions**: Successful execute.
- **Test action**: Execute a write; inspect `_sheetsql_state` and the subsequent audit outcome event.
- **Expected result**: The data change and the `_sheetsql_state` update (`applied_seq`, rows/tables) commit in the **same** SQLite transaction on `working.db`. The audit `execute_outcome` event is appended afterward (separate from that transaction) and its seq matches the recorded `applied_seq`.
- **Priority**: Critical

### T-AUD-03 — Reconciliation of interrupted execute
- **Requirement**: ARCHITECTURE §11.4
- **Preconditions**: Crash after intent committed but before/during outcome (must be induced).
- **Test action**: Restart; observe recovery.
- **Expected result**: Outcome recorded as `interrupted` or `reconciled_applied` according to `applied_seq` comparison; anomalies logged when inconsistent.
- **Priority**: Critical
- **Note**: Controlled crash points require fault injection or process kill at precise moments **[G6]**.

### T-AUD-04 — Import reconciliation
- **Requirement**: ARCHITECTURE §11.4 (import rows)
- **Preconditions**: Crash between source merge and working copy / outcome.
- **Test action**: Restart.
- **Expected result**: Missing tables re-copied or outcome marked `interrupted`; source hash re-baselined when applicable.
- **Priority**: Critical

### T-AUD-05 — No cell values in audit or application logs (I-12)
- **Requirement**: ARCHITECTURE I-12, §11.2, §19
- **Preconditions**: Operations that process real data.
- **Test action**: Perform query/execute/import/export; inspect audit events and application logs.
- **Expected result**: SQL text may appear; cell values and result rows never appear.
- **Priority**: Critical

### T-AUD-06 — Markdown log generation and redaction
- **Requirement**: API_CONTRACT §2.17; ARCHITECTURE §11.5
- **Preconditions**: Session with multiple operations across files.
- **Test action**: `GET …/log.md` and `…/log.md?redact=true`.
- **Expected result**: Structured Markdown with per-file sections, cross-file ops, chronological index; redaction heuristic applied when requested; header warns of incompleteness; generation itself logged.
- **Priority**: High

### T-AUD-07 — Activity JSON endpoint
- **Requirement**: API_CONTRACT §2.16
- **Preconditions**: Events exist.
- **Test action**: `GET …/log?after_seq=…&limit=…`.
- **Expected result**: Events with seq/ts/kind/ref_seq/data; no cell values; pagination via `next_after_seq`.
- **Priority**: Medium

### T-AUD-08 — Audit DB size cap
- **Requirement**: ARCHITECTURE §11.5, §18 `AUDIT_DB_MAX_BYTES`
- **Preconditions**: Audit DB at or over limit (must be induced).
- **Test action**: Attempt mutation.
- **Expected result**: `422 LIMIT_EXCEEDED` (audit_db_size); mutation refused.
- **Priority**: High

---

## 6. Reset behavior

### T-RST-01 — Reset requires confirmation
- **Requirement**: API_CONTRACT §2.7
- **Preconditions**: Workspace with modifications.
- **Test action**: `POST …/reset` without `confirm: true`.
- **Expected result**: `400 CONFIRMATION_REQUIRED`.
- **Priority**: High

### T-RST-02 — Reset restores working from verified source
- **Requirement**: API_CONTRACT §2.7; ARCHITECTURE §8.6, I-2
- **Preconditions**: Modified working tables; source seal intact.
- **Test action**: `POST …/reset` with `{"confirm": true}`.
- **Expected result**: `200 {"status": "committed", …}`; working data matches source; `applied_seq` stamped with reset intent seq; audit history preserved; all files’ tables restored (including those imported after earlier edits).
- **Priority**: Critical

### T-RST-03 — Reset fails closed on source seal mismatch
- **Requirement**: ARCHITECTURE §8.6 step 2
- **Preconditions**: Source seal deliberately mismatched (fixture).
- **Test action**: Reset.
- **Expected result**: `500 INTEGRITY_ERROR`; nothing changed.
- **Priority**: Critical
- **Note**: Requires controlled seal corruption; currently needs fixture support.

### T-RST-04 — Reset is exclusive
- **Requirement**: ARCHITECTURE §9 gate rules
- **Preconditions**: Concurrent reader or another mutation.
- **Test action**: Issue reset while another exclusive operation is in flight.
- **Expected result**: Second request receives `503 ENGINE_BUSY`.
- **Priority**: High

---

## 7. Original file integrity

### T-ORIG-01 — Original bytes never modified (I-1)
- **Requirement**: ARCHITECTURE I-1, §6, §14
- **Preconditions**: Uploaded file.
- **Test action**: After any sequence of import/execute/export/reset, download original and recompute SHA-256.
- **Expected result**: Matches recorded hash; file mode `0400`; stored once with `O_EXCL`.
- **Priority**: Critical

### T-ORIG-02 — Download verifies hash before any byte is sent
- **Requirement**: API_CONTRACT §2.11; ARCHITECTURE §14
- **Preconditions**: Intact original.
- **Test action**: `GET …/files/{id}/original`.
- **Expected result**: Stream of exact bytes; `X-Content-SHA256` header; correct Content-Disposition (RFC 5987).
- **Priority**: Critical

### T-ORIG-03 — Corrupted original detected
- **Requirement**: API_CONTRACT §2.11 (`ORIGINAL_CORRUPTED`); ARCHITECTURE I-1
- **Preconditions**: Stored original bytes altered after upload (fixture).
- **Test action**: Download.
- **Expected result**: `500 ORIGINAL_CORRUPTED`; no body sent.
- **Priority**: Critical
- **Note**: Requires controlled corruption of the on-disk original **[G9]**.

### T-ORIG-04 — Meta sidecar is sole non-DB record of upload
- **Requirement**: ARCHITECTURE §6
- **Preconditions**: Uploaded file.
- **Test action**: Inspect `file_NNN.meta.json`.
- **Expected result**: Contains file_id, original_filename, format, size_bytes, sha256, uploaded_at, audit_seq; mode `0400`; written once.
- **Priority**: Medium

---

## 8. Export functionality

### T-EXP-01 — Create XLSX export (per_file / combined / table)
- **Requirement**: API_CONTRACT §2.18; ARCHITECTURE §13
- **Preconditions**: Imported tables, possibly modified.
- **Test action**: `POST …/exports` with each valid scope/format combination.
- **Expected result**: `200` with artifacts list, warnings (always includes `NORMALIZED_WORKBOOK` for XLSX), `audit_seq_reflected`, `stale: false` initially.
- **Priority**: Critical

### T-EXP-02 — CSV only allowed for scope=table
- **Requirement**: API_CONTRACT §2.18
- **Preconditions**: None.
- **Test action**: Request CSV with `per_file` or `combined`.
- **Expected result**: `400 INVALID_REQUEST` (or equivalent rejection).
- **Priority**: High

### T-EXP-03 — Download artifact
- **Requirement**: API_CONTRACT §2.20
- **Preconditions**: Successful export.
- **Test action**: `GET …/exports/{export_id}/artifacts/{artifact_id}`.
- **Expected result**: Correct Content-Type, Content-Disposition, `X-Content-SHA256`; bytes match recorded hash.
- **Priority**: Critical

### T-EXP-04 — Export expiry
- **Requirement**: API_CONTRACT §2.19 (`EXPORT_EXPIRED`); ARCHITECTURE §13, §18 `EXPORT_TTL_S`
- **Preconditions**: Export older than TTL (or force clock / purge).
- **Test action**: GET metadata or artifact.
- **Expected result**: `410 EXPORT_EXPIRED`.
- **Priority**: High

### T-EXP-05 — Stale flag after subsequent mutation
- **Requirement**: API_CONTRACT §2.18 / §2.19
- **Preconditions**: Export created; then execute or import that advances `workspace_rev`.
- **Test action**: `GET …/exports/{id}`.
- **Expected result**: `stale: true`.
- **Priority**: Medium

### T-EXP-06 — Formula safety on export (I-7)
- **Requirement**: ARCHITECTURE §13, I-7
- **Preconditions**: Cells whose text begins with `=`, `+`, `-`, `@`.
- **Test action**: Export XLSX (and CSV with/without `sanitize_formulas`).
- **Expected result**: XLSX uses explicit string writes (never formula cells); CSV respects `sanitize_formulas` option (default off).
- **Priority**: Critical

### T-EXP-07 — Excel limits enforced
- **Requirement**: ARCHITECTURE §13
- **Preconditions**: Sheet names, cell lengths, row counts that hit Excel limits.
- **Test action**: Export.
- **Expected result**: Sheet rename warnings, cell truncation with examples (≤ 10), `EXPORT_FAILED` + hint for > 1 048 575 rows when using XLSX.
- **Priority**: High

### T-EXP-08 — Hidden sheet handling on export
- **Requirement**: ARCHITECTURE §13 **[G8]**
- **Preconditions**: Tables with `hidden` / `very_hidden` state.
- **Test action**: Export XLSX.
- **Expected result**: Sheets marked hidden; `very_hidden` may degrade with warning; at least one sheet forced visible if all would be hidden.
- **Priority**: Medium

### T-EXP-09 — Export works in recovered state
- **Requirement**: API_CONTRACT §2.18 (explicitly notes RECOVERY_REQUIRED is not raised)
- **Preconditions**: `state = recovered`.
- **Test action**: Create and download export.
- **Expected result**: Succeeds.
- **Priority**: High

### T-EXP-10 — Export is shared long-reader (blocks mutations)
- **Requirement**: ARCHITECTURE §9
- **Preconditions**: Export in progress.
- **Test action**: Attempt execute / import-merge / reset / resume.
- **Expected result**: `503 ENGINE_BUSY`.
- **Priority**: High

### T-EXP-11 — Per-file and combined export round-trip (G12)
- **Requirement**: ARCHITECTURE §13, §20 **[G12]**; API_CONTRACT §2.18–§2.20
- **Preconditions**: At least two imported files with known row/column content (including mixed logical types, NULLs, and any post-import modifications).
- **Test action**: (1) Create a `per_file` XLSX export for selected files; download each artifact. (2) Create a `combined` XLSX export; download the artifact. (3) Re-import or otherwise read the exported workbooks and compare cell values, column order, and row counts against the corresponding `working.db` tables (ordered by `rowid`, headers from `original_header`).
- **Expected result**: Exported content matches the working data for the selected tables (within the documented normalizations: ISO date text, bool 0/1 handling, explicit string writes, sheet-name rules, and stated warnings). Round-trip verifies data fidelity, not merely successful artifact creation and download.
- **Priority**: Critical
- **Note**: Closes the content-verification half of **[G12]**; writer constant-memory behavior remains a separate spike concern.

---

## 9. Authentication and Host / Origin restrictions

### T-AUTH-01 — Missing / invalid token → 401
- **Requirement**: API_CONTRACT §1 (Authentication)
- **Preconditions**: Any protected endpoint.
- **Test action**: Omit Authorization header or supply wrong token.
- **Expected result**: `401 UNAUTHORIZED`.
- **Priority**: Critical

### T-AUTH-02 — Token never accepted in URL or cookie
- **Requirement**: API_CONTRACT §1; ARCHITECTURE §15
- **Preconditions**: None.
- **Test action**: Attempt to pass token via query string or cookie.
- **Expected result**: Still 401 (token only via Bearer header).
- **Priority**: Critical

### T-AUTH-03 — Host allowlist
- **Requirement**: API_CONTRACT §1; ARCHITECTURE §16 (DNS rebinding)
- **Preconditions**: None.
- **Test action**: Request with `Host` other than `127.0.0.1:<port>` or `localhost:<port>`.
- **Expected result**: `403 FORBIDDEN_HOST`.
- **Priority**: Critical
- **Note**: Exact behavior under WSL2 forwarding is **[G11]**.

### T-AUTH-04 — Origin check
- **Requirement**: API_CONTRACT §1
- **Preconditions**: Request that includes Origin header.
- **Test action**: Origin not equal to `http://127.0.0.1:<port>` or `http://localhost:<port>`.
- **Expected result**: `403 FORBIDDEN_ORIGIN`.
- **Priority**: Critical

### T-AUTH-05 — Sec-Fetch-Site when present
- **Requirement**: API_CONTRACT §1; ARCHITECTURE §16
- **Preconditions**: Browser-like request.
- **Test action**: `Sec-Fetch-Site` value other than `same-origin` or `none`.
- **Expected result**: Rejected (per contract).
- **Priority**: High

### T-AUTH-06 — /health and static files unauthenticated
- **Requirement**: API_CONTRACT §1, §2.1; ARCHITECTURE §15
- **Preconditions**: None.
- **Test action**: GET `/health` and whitelisted static paths without token.
- **Expected result**: Success (200 or static content).
- **Priority**: High

### T-AUTH-07 — Non-whitelisted paths → 404
- **Requirement**: API_CONTRACT §1 (Static routes)
- **Preconditions**: None.
- **Test action**: GET `/docs`, `/redoc`, `/openapi.json`, arbitrary paths outside whitelist and `/api/v1`.
- **Expected result**: `404`. FastAPI docs routes disabled.
- **Priority**: High

---

## 10. Resource limits and timeouts

### T-LIM-01 — Query / execute timeouts
- **Requirement**: ARCHITECTURE §10.4, §18; API_CONTRACT `TIMEOUT`
- **Preconditions**: Statement that exceeds `QUERY_TIMEOUT_S` / `EXECUTE_TIMEOUT_S`.
- **Test action**: Long-running SQL.
- **Expected result**: `408 TIMEOUT`; nothing applied on write path; progress handler / interrupt used.
- **Priority**: High

### T-LIM-02 — SQL length limit
- **Requirement**: ARCHITECTURE §10.4, §18 `MAX_SQL_CHARS`
- **Preconditions**: Oversized SQL string.
- **Test action**: Submit on /query or /execute.
- **Expected result**: Rejected (limit enforced via setlimit or equivalent).
- **Priority**: High

### T-LIM-03 — Result truncation
- **Requirement**: API_CONTRACT §1.4; ARCHITECTURE §18 `MAX_DISPLAY_ROWS`, `MAX_RESULT_BYTES`
- **Preconditions**: Query returning more than 1000 rows or > 5 MiB.
- **Test action**: Query.
- **Expected result**: `truncated: true`, `truncated_reason` ∈ {`"rows"`, `"bytes"`}; at most 1000 rows returned.
- **Priority**: High

### T-LIM-04 — Working DB size limit
- **Requirement**: ARCHITECTURE §18 `WORKING_DB_MAX_BYTES`; API_CONTRACT `LIMIT_EXCEEDED`
- **Preconditions**: Execute that would exceed max_page_count.
- **Test action**: Large write.
- **Expected result**: `422 LIMIT_EXCEEDED (working_db_size)`.
- **Priority**: High

### T-LIM-05 — Concurrent mutation serialization
- **Requirement**: ARCHITECTURE §9
- **Preconditions**: One exclusive operation in flight.
- **Test action**: Second exclusive request (execute/import/reset/resume).
- **Expected result**: `503 ENGINE_BUSY` with `Retry-After: 2`.
- **Priority**: Critical

### T-LIM-06 — Single upload slot
- **Requirement**: ARCHITECTURE §9 (“One upload stream at a time; independent of the mutation gate.”)
- **Preconditions**: One upload stream active.
- **Test action**: Issue a second concurrent upload while the first is still streaming.
- **Expected result**: The specification requires a single upload slot but does **not** define the exact HTTP status, error code, or blocking behavior for the second concurrent request. Treat the precise response as an **unresolved implementation detail**. The test must still demonstrate that only one upload stream is accepted at a time (e.g. second stream does not create a second `file_id` or corrupt the first).
- **Priority**: Medium

### T-LIM-07 — Child memory / time limits on import & export
- **Requirement**: ARCHITECTURE §12.2, §13, §18
- **Preconditions**: Pathological input.
- **Test action**: Trigger child limits.
- **Expected result**: Child killed; parent returns appropriate failure; workspace DBs untouched.
- **Priority**: High
- **Note**: Final numeric values provisional until **[G10]**.

---

## 11. Static GitHub Pages mode versus local engine mode

### T-UI-01 — Local mode detection
- **Requirement**: ARCHITECTURE §2, §15
- **Preconditions**: Page loaded from `http://127.0.0.1:8765/` or `localhost`.
- **Test action**: Observe frontend behavior.
- **Expected result**: Local mode; health polling every 5 s; API calls issued to same origin.
- **Priority**: Critical

### T-UI-02 — Shell mode on GitHub Pages
- **Requirement**: ARCHITECTURE §2, §15
- **Preconditions**: Page loaded from `https://setfop.in/SheetSQL/` (or any non-localhost host).
- **Test action**: Observe network and UI.
- **Expected result**: Shell mode permanently offline; **no** API requests issued; “engine offline / run locally” shell rendered.
- **Priority**: Critical

### T-UI-03 — 127.0.0.1 vs localhost origin separation
- **Requirement**: ARCHITECTURE §2
- **Preconditions**: None.
- **Test action**: Use both hosts; inspect `sessionStorage`.
- **Expected result**: Separate storage; document recommends consistent use of `http://127.0.0.1:8765/`.
- **Priority**: Medium

### T-UI-04 — CSP and no-innerHTML rule
- **Requirement**: ARCHITECTURE §15, §16
- **Preconditions**: Local engine and Pages copy.
- **Test action**: Inspect response headers / meta CSP; attempt to verify render path uses only `textContent`.
- **Expected result**: CSP matches stated policy; static assets relative; no `innerHTML` / `insertAdjacentHTML` / `eval` in render path.
- **Priority**: High
- **Note**: Full static analysis of JS is a QA suggestion beyond pure black-box API testing.

### T-UI-05 — Pages publish constraints (read-only inspection)
- **Requirement**: ARCHITECTURE §17 **[G1][G2][G3]**
- **Preconditions**: Access to repo settings and live site (read-only).
- **Test action**: Follow the inspection checklist in §17; optional probe file under `SheetSQL/` only.
- **Expected result**: Content under `SheetSQL/` is served at `https://setfop.in/SheetSQL/` (exact-case path). Files and settings outside `SheetSQL/` remain untouched (root hashes and Pages configuration unchanged). Relative paths and MIME types for the published `SheetSQL/` assets are correct; no secrets committed.
- **Priority**: High
- **Note**: These are deployment gates, not runtime functional tests. The policy is that nothing outside `SheetSQL/` is edited; it does not assert that the Pages site contains exclusively `SheetSQL/` content.

---

## Requirements that cannot yet be fully tested

The following are explicitly called out in the specifications as pending verification, spikes, or fixtures. They appear in the draft above with notes; they cannot be closed until the listed gaps are filled.

| Gap | Controlling reference | Why untestable now |
|---|---|---|
| Reader behavior on ugly fixtures (all four formats, 1900/1904 dates, leap-year bug) | ARCHITECTURE §4, §12.4, **[G4]** | No fixture generator or spike results yet |
| Formula cached-value detection reliability | **[G7]** | Depends on calamine capabilities not yet proven |
| Hidden / very_hidden round-trip fidelity | **[G8]** | Reader/writer support pending confirmation |
| Authorizer coverage of VACUUM and every internal step | **[G5]** | Must be proven on the real WSL SQLite build |
| Controlled crash / fault-injection points for reconciliation | **[G6]**, §19 fault_point | Requires `SHEETSQL_TEST_MODE` + fault names exercised end-to-end |
| Original SHA-256 preservation under all paths | **[G9]** | Needs deliberate on-disk corruption fixtures |
| Final numeric limits after benchmarks | **[G10]**, BENCHMARKS.md | Limits are provisional |
| WSL2 localhost forwarding & LAN refusal | **[G11]** | Environment-specific reachability |
| Per-file / combined export content round-trip + XlsxWriter constant-memory behavior | **[G12]** | Content round-trip covered by T-EXP-11; writer constant-memory spike still pending |
| Pages publish mechanism and root isolation | **[G1][G2][G3]** | Read-only inspection of live repo/Pages not yet performed |
| Exact child-process kill timing and PDEATHSIG | §12.2 | OS/process-control details |

---

## Explicit vs. additional QA suggestions

**Explicitly required by the documents** (must pass for V1):
- All invariants I-1 … I-14 and the gate matrix in ARCHITECTURE §20.
- Every error code and status transition listed in API_CONTRACT §1.2 and the endpoint sections.
- Gate rules in §9, authorizer matrix in §10, audit protocol in §11, import/export pipelines in §12–13, download guarantees in §14.

**Additional QA suggestions** (adversarial, not inventing new product requirements):
- Concurrent reader + exclusive mutation interleaving beyond the stated 5 s busy-wait.
- Extremely long identifiers after sanitization (boundary of 64-char limit).
- Unicode / RTL / control characters in original filenames and sheet names (sanitization + Content-Disposition).
- Repeated reset / import / execute cycles looking for audit-seq monotonicity and disk-quota exhaustion.
- Verification that application logs never contain SQL literals that embed cell-like values (strengthening I-12).
- Browser-specific download path using `fetch` + Blob for the three download categories (stated in §14).
- Confirmation that `sessionStorage` key namespace `sheetsql.v1.*` is respected and that token is cleared on tab close.

These suggestions do not alter the contract; they only increase confidence that the stated invariants hold under stress.

---

## Recommended next steps for the formal TEST_PLAN.md

1. Promote each Critical/High item above into a concrete test case with fixture names once `engine/tests/fixtures/generate.py` exists.
2. Map every **[G#]** to a named test module (`test_life.py`, `test_sql.py`, `test_imp.py`, …) as already foreshadowed in ARCHITECTURE §20.
3. Add contract-conformance suite (§T-API) that walks every endpoint against the error-code table.
4. Record pass/fail and any DECISIONS entries required when a gate is closed.

*End of TEST_PLAN_DRAFT.md*
