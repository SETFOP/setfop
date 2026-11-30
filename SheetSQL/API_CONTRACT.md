# SheetSQL by SETFOP — API CONTRACT (v1)

| | |
|---|---|
| Spec revision | v1 frozen, rev 1 (2026-11-30) |
| Base path | `/api/v1` |
| Authority | This is the authoritative HTTP contract. Backend and frontend are built against it independently. Behavior it does not define is defined in `ARCHITECTURE.md`. |
| Change policy | Additive, optional response fields are allowed within v1; clients must ignore unknown fields. Any other change requires a `DECISIONS.md` entry and, if breaking, `/api/v2`. |
| Status | Contract-conformance tests (`TEST_PLAN` §T-API) are **not yet written or run**. |

---

## 1. Conventions

**Transport:** HTTP on `127.0.0.1:<port>` (default 8765). JSON is UTF-8 (`application/json`) unless stated. The same origin serves the UI and the API; there is **no CORS**.

**Authentication:** `Authorization: Bearer <owner_token>` on every endpoint except `GET /health` and the whitelisted static files. Missing/invalid → `401 UNAUTHORIZED`. The token is never accepted in URLs or cookies.

**Host/Origin checks (all endpoints):** `Host` must be `127.0.0.1:<port>` or `localhost:<port>` (else `403 FORBIDDEN_HOST`). If `Origin` is present it must equal `http://127.0.0.1:<port>` or `http://localhost:<port>` (else `403 FORBIDDEN_ORIGIN`). If `Sec-Fetch-Site` is present it must be `same-origin` or `none`.

**Static routes (unauthenticated, GET only, exact whitelist):** `/`, `/index.html`, `/style.css`, `/js/app.js`, `/js/api.js`, `/js/state.js`, `/js/render.js`. Everything else outside `/api/v1` → `404`. `/docs`, `/redoc`, `/openapi.json` are disabled.

**Identifiers:** `workspace_id` = 32 hex chars. `file_id` = `file_NNN`. `export_id`, `artifact_id` = opaque 16-hex strings. `{table_name}` is URL-encoded and must match a registry table name exactly.

**Timestamps:** UTC ISO-8601 with milliseconds and `Z`.

**Revision:** every response body about a workspace carries `workspace_rev` (integer, informational; no optimistic-concurrency semantics in v1).

**Gates and busy:** operations are serialized per ARCHITECTURE §9. A refused concurrent request returns `503 ENGINE_BUSY` with `Retry-After: 2`.

**Recovered state:** if the workspace `state` is `recovered`, upload/import/execute/reset return `409 RECOVERY_REQUIRED` until `POST …/resume`.

### 1.1 Error envelope (all non-2xx JSON)

```json
{
  "error": {
    "code": "SQL_ERROR",
    "message": "Human-readable summary",
    "detail": { },
    "position": null,
    "audit_seq": 42
  }
}
```
`position` is `{ "offset": int }` for SQL errors when SQLite reports it, else `null`. `audit_seq` is the related audit event when one exists, else `null`. `message`/`detail` never contain cell values; text is truncated to 500 chars.

### 1.2 Error codes

| Code | HTTP | Meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | Malformed JSON/params |
| `CONFIRMATION_REQUIRED` | 400 | A required confirmation flag is missing |
| `UNAUTHORIZED` | 401 | Missing/invalid token |
| `FORBIDDEN_HOST` / `FORBIDDEN_ORIGIN` | 403 | Host/Origin check failed |
| `WORKSPACE_NOT_FOUND` | 404 | Unknown/stale workspace id |
| `FILE_NOT_FOUND` / `TABLE_NOT_FOUND` / `EXPORT_NOT_FOUND` / `ARTIFACT_NOT_FOUND` | 404 | Unknown resource |
| `SQL_ERROR` | 400 | SQLite rejected the statement (syntax, no such table/column, constraint…) |
| `STATEMENT_DENIED` | 403 | Authorizer or backstop denied the statement; `detail.reason` names the class (e.g. `ATTACH`, `DDL`, `PRAGMA`) |
| `WRITE_REQUIRES_EXECUTE` | 409 | `/query` received a data-modifying statement; resend to `/execute` |
| `NOT_A_WRITE_STATEMENT` | 400 | `/execute` received a statement that modifies nothing (e.g. SELECT, EXPLAIN) |
| `TIMEOUT` | 408 | Statement exceeded its time limit; nothing applied |
| `WORKSPACE_EXISTS` | 409 | A workspace already exists |
| `DUPLICATE_FILE` | 409 | Same SHA-256 as an existing file; `detail.existing_file_id` |
| `ALREADY_IMPORTED` | 409 | File already imported |
| `RECOVERY_REQUIRED` | 409 | Mutation attempted while `state = recovered` |
| `NOT_IN_RECOVERY` | 409 | `resume` called while `active` |
| `PAYLOAD_TOO_LARGE` | 413 | Upload exceeded `MAX_UPLOAD_BYTES` (partial data discarded) |
| `UNSUPPORTED_FORMAT` | 415 | Extension/magic not one of `.xlsx .xls .csv .ods`, or encrypted file |
| `IMPORT_FAILED` | 422 | Parse failure; `detail.reason ∈ {PARSE_ERROR, ENCRYPTED_FILE, ARCHIVE_LIMIT_EXCEEDED, CHILD_MEMORY_LIMIT, CHILD_TIMEOUT}` |
| `LIMIT_EXCEEDED` | 422 | `detail` = `{limit, max, observed, sheet?}`; limits: `rows_per_sheet`, `columns_per_sheet`, `cells_per_sheet`, `tables_per_workspace`, `files_per_workspace`, `workspace_disk`, `working_db_size`, `audit_db_size`, `excel_rows` |
| `EXPORT_EXPIRED` | 410 | Export artifacts were purged |
| `ENGINE_BUSY` | 503 | Concurrent operation, export in progress, or shutting down |
| `ORIGINAL_CORRUPTED` | 500 | Stored original failed SHA-256 verification; no body sent |
| `INTEGRITY_ERROR` | 500 | Source seal/`quick_check` failure; `detail.component ∈ {source, working, audit}` |
| `AUDIT_UNAVAILABLE` | 500 | Audit append failed; operation refused |
| `EXPORT_FAILED` | 500 | Export child failed; nothing served |
| `INTERNAL_ERROR` | 500 | Unexpected; no stack trace exposed |

A bad SQL statement is **never** a 500.

### 1.3 Value encoding in result sets

JSON cannot represent every SQLite value. Cell values are:

| SQLite value | JSON |
|---|---|
| NULL | `null` |
| TEXT | string |
| INTEGER within ±(2^53 − 1) | number |
| INTEGER outside that range | `{"$int": "9007199254740993"}` |
| REAL (finite) | number |
| REAL NaN/±Infinity | `{"$real": "inf"}` / `"-inf"` / `"nan"` |
| BLOB | `{"$blob": {"length": 1024}}` (bytes are never sent) |

### 1.4 Result-set shape (query and preview)

```json
{
  "columns": [ {"name": "id", "decltype": "INTEGER"}, {"name": "name", "decltype": "TEXT"} ],
  "rows": [ [1, "A"], [2, "B"] ],
  "row_count": 2,
  "truncated": false,
  "truncated_reason": null,
  "elapsed_ms": 12,
  "tables_read": ["employees"],
  "audit_seq": 17,
  "workspace_rev": 4
}
```
`columns` is an ordered array (duplicate names are preserved). `rows` is an array of arrays aligned with `columns`. `row_count` = rows **returned**; no total is promised. `truncated_reason ∈ {null, "rows", "bytes"}` (limits: 1,000 rows, 5 MiB). `decltype` may be `null` for expressions.

---

## 2. Endpoints

### 2.1 `GET /health` — no auth
```json
200 {"status": "ok", "engine_version": "1.0.0", "api_version": "v1"}
503 {"status": "shutting_down", ...}
```
Minimal on purpose. Drives the engine-offline UI.

### 2.2 `GET /workspaces`
Returns zero or one workspace so any tab can recover after refresh.
```json
200 {"workspaces": [ {"workspace_id": "…", "state": "active", "created_at": "…"} ]}
```

### 2.3 `POST /workspaces`
Body: `{"replace": false}` (optional).
- `201` → workspace object (§3.1). Creates empty `source.db`, `working.db`, `audit.db`.
- `409 WORKSPACE_EXISTS` unless `replace: true` (deletes the existing workspace, including originals and log, then creates a new one).

### 2.4 `GET /workspaces/{id}`
`200` → workspace object (§3.1). `404 WORKSPACE_NOT_FOUND` if the id is not the current workspace.

### 2.5 `DELETE /workspaces/{id}?confirm=true`
Deletes originals, databases, staging, exports. Without `confirm=true` → `400 CONFIRMATION_REQUIRED`.
`200 {"deleted": true}`. Also the way to **discard** a recovered workspace.

### 2.6 `POST /workspaces/{id}/resume`
Acknowledge a recovered session and continue working. `200` → workspace object (state `active`). `409 NOT_IN_RECOVERY` / `500 INTEGRITY_ERROR` (if any integrity check failed).

### 2.7 `POST /workspaces/{id}/reset`
Body: `{"confirm": true}` (required, else `400 CONFIRMATION_REQUIRED`).
Restores `working.db` from the verified `source.db`; discards all modifications to all tables; audit preserved.
```json
200 {"status": "committed", "audit_seq": 31, "workspace_rev": 9}
500 INTEGRITY_ERROR (source seal mismatch; nothing changed)
```

### 2.8 `POST /workspaces/{id}/files` — upload
- Body: **raw bytes** (`Content-Type: application/octet-stream`), streamed.
- Query: `filename` (URL-encoded, required), `confirm_duplicate` (default `false`).
- Enforces `MAX_UPLOAD_BYTES` while streaming (does not trust `Content-Length`).
```json
201 {
  "file_id": "file_001",
  "original_filename": "employees.xlsx",
  "format": "xlsx",
  "size_bytes": 184233,
  "sha256": "…",
  "uploaded_at": "…",
  "status": "uploaded",
  "tables": [],
  "audit_seq": 5
}
```
Errors: `413`, `415`, `409 DUPLICATE_FILE`, `422 LIMIT_EXCEEDED (files_per_workspace)`, `409 RECOVERY_REQUIRED`, `503 ENGINE_BUSY`.

### 2.9 `POST /workspaces/{id}/files/{file_id}/import`
Body (all optional):
```json
{
  "header_row": 1,
  "all_text": false,
  "csv": {"delimiter": null, "encoding": null}
}
```
- `header_row`: 1-based integer, or `null` for "no header row". Applies to every sheet. Default `1`.
- `csv.delimiter`: `null` (auto) | `","` | `";"` | `"\t"` | `"|"`. `csv.encoding`: `null` (auto: UTF-8-sig then cp1252) | `"utf-8"` | `"utf-8-sig"` | `"cp1252"` | `"latin-1"`.
- Allowed only when the file status is `uploaded` or `import_failed`, else `409 ALREADY_IMPORTED`.

```json
200 {
  "file_id": "file_001",
  "status": "imported",
  "duration_ms": 1830,
  "sheets": [
    {
      "sheet_name": "Employees",
      "sheet_index": 0,
      "hidden_state": "visible",
      "table_name": "Employees",
      "skipped": false,
      "skip_reason": null,
      "row_count": 12000,
      "columns": [
        {"sql_name": "emp_id", "original_header": "Emp ID", "logical_type": "text", "sqlite_type": "TEXT"}
      ]
    }
  ],
  "warnings": [
    {"code": "CELL_ERROR_VALUE", "sheet": "Employees", "count": 3, "examples": ["B7", "B9", "B20"], "message": "…"}
  ],
  "audit_seq": 7,
  "workspace_rev": 2
}
```
`examples` are cell **references**, at most 10, never contents.

Warning codes: `EMPTY_SHEET_SKIPPED`, `TABLE_RENAMED`, `HEADER_RENAMED`, `TYPE_FALLBACK_TEXT`, `LARGE_INTEGER_AS_TEXT`, `CELL_ERROR_VALUE`, `FORMULA_NO_CACHED_VALUE`, `FORMULA_CACHE_UNVERIFIABLE`, `ENCODING_FALLBACK`, `ROWS_ABOVE_HEADER_DISCARDED`, `TRAILING_EMPTY_ROWS_IGNORED`, `HIDDEN_SHEET_IMPORTED`, `HIDDEN_STATE_UNKNOWN`, `MERGED_CELLS_DETECTED`.

Failure: `422 IMPORT_FAILED` / `422 LIMIT_EXCEEDED`; the whole file is rejected; the original stays available; status becomes `import_failed`.

### 2.10 `GET /workspaces/{id}/files`
```json
200 {"files": [ <file object as in 2.8, status ∈ uploaded|imported|import_failed, tables: ["Employees"]> ], "workspace_rev": 4}
```

### 2.11 `GET /workspaces/{id}/files/{file_id}/original` — **Download 1**
Streams the exact original bytes after verifying SHA-256.
Headers: `Content-Type: application/octet-stream`, `Content-Disposition: attachment; filename="<ascii-fallback>"; filename*=UTF-8''<encoded original name>`, `X-Content-SHA256: <hex>`, `X-Content-Type-Options: nosniff`.
Errors: `404 FILE_NOT_FOUND`, `500 ORIGINAL_CORRUPTED`.

### 2.12 `GET /workspaces/{id}/tables`
```json
200 {
  "tables": [
    {
      "table_name": "Employees",
      "file_id": "file_001",
      "sheet_name": "Employees",
      "hidden_state": "visible",
      "rows_source": 12000,
      "rows_working": 11990,
      "columns": [ {"sql_name": "emp_id", "original_header": "Emp ID", "logical_type": "text", "sqlite_type": "TEXT"} ]
    }
  ],
  "workspace_rev": 4
}
```

### 2.13 `GET /workspaces/{id}/tables/{table_name}/preview?limit=100&offset=0&source=false`
Result-set shape (§1.4) ordered by `rowid`. `limit ≤ 1000`. `source=true` previews the baseline (`src`). `404 TABLE_NOT_FOUND`.

### 2.14 `POST /workspaces/{id}/query` — read path
Body: `{"sql": "SELECT …", "limit": 1000}` (`limit` optional, ≤ 1000; one statement; ≤ `MAX_SQL_CHARS`).
- `200` → result set (§1.4).
- The baseline is addressable as `src.<table>`; the working tables as `<table>`.
- A statement that would modify data → `409 WRITE_REQUIRES_EXECUTE` (nothing applied; logged).
- `400 SQL_ERROR`, `403 STATEMENT_DENIED`, `408 TIMEOUT`, `503 ENGINE_BUSY`.

### 2.15 `POST /workspaces/{id}/execute` — write path
Body: `{"sql": "UPDATE …"}`. Allowed statement classes: `INSERT`, `UPDATE`, `DELETE` on registered tables. One statement, one atomic transaction. `RETURNING` output is discarded.
```json
200 {
  "status": "committed",
  "rows_affected": 17,
  "tables_read": ["employees"],
  "tables_written": ["employees"],
  "elapsed_ms": 9,
  "audit_seq": 22,
  "workspace_rev": 5
}
```
Errors: `400 SQL_ERROR` ("failed, nothing applied"), `400 NOT_A_WRITE_STATEMENT`, `403 STATEMENT_DENIED`, `408 TIMEOUT`, `409 RECOVERY_REQUIRED`, `422 LIMIT_EXCEEDED (working_db_size)`, `500 AUDIT_UNAVAILABLE`, `503 ENGINE_BUSY`. Every failure carries `audit_seq` of the recorded attempt.

### 2.16 `GET /workspaces/{id}/log?after_seq=0&limit=200` — activity (JSON)
```json
200 {
  "events": [ {"seq": 22, "ts": "…", "kind": "execute_outcome", "ref_seq": 21, "data": { } } ],
  "next_after_seq": 22,
  "workspace_rev": 5
}
```
`limit ≤ 1000`. Contains SQL text and metadata, never cell values.

### 2.17 `GET /workspaces/{id}/log.md?redact=false` — **Download 2**
`200 text/markdown; charset=utf-8`, `Content-Disposition: attachment; filename="sheetsql_session_log.md"`. `redact=true` applies **heuristic** literal redaction and comment stripping (the file header states it may be incomplete). Available in `active` and `recovered` states. Generation is itself logged (`log_downloaded`) after the file is produced.

### 2.18 `POST /workspaces/{id}/exports` — create **Download 3**
```json
{
  "scope": "per_file",
  "format": "xlsx",
  "file_ids": ["file_001"],
  "table": null,
  "options": {
    "csv": {"delimiter": ",", "bom": true, "boolean_format": "TRUE_FALSE", "sanitize_formulas": false}
  }
}
```
- `scope ∈ {per_file, combined, table}`; `format ∈ {xlsx, csv}`.
- `file_ids` optional (default: all imported files) for `per_file`/`combined`. `table` required for `scope=table`.
- `format=csv` requires `scope=table`. `.xls`/`.ods` are not accepted (`415 UNSUPPORTED_FORMAT`).
- `delimiter ∈ {",", ";", "\t"}`; `boolean_format ∈ {"TRUE_FALSE", "ONE_ZERO"}`.
- Synchronous in v1, but the response carries `status` so polling can be introduced without breaking the contract.

```json
200 {
  "export_id": "…",
  "status": "succeeded",
  "scope": "per_file",
  "format": "xlsx",
  "created_at": "…",
  "expires_at": "…",
  "audit_seq_reflected": 22,
  "stale": false,
  "warnings": [
    {"code": "NORMALIZED_WORKBOOK", "message": "…"},
    {"code": "CELL_TRUNCATED", "table": "notes", "column": "body", "count": 2, "examples": [{"rowid": 14}]}
  ],
  "artifacts": [
    {"artifact_id": "…", "filename": "employees_modified.xlsx", "size_bytes": 53211,
     "sha256": "…", "file_id": "file_001", "tables": ["Employees"]}
  ],
  "audit_seq": 23,
  "workspace_rev": 5
}
```
Warning codes: `NORMALIZED_WORKBOOK` (always for XLSX), `FORMULAS_STATIC`, `STYLES_AND_MERGES_NOT_PRESERVED`, `SHEET_RENAMED`, `HEADER_BLANK_REPLACED`, `TYPE_FALLBACK`, `DATE_UNPARSEABLE`, `CELL_TRUNCATED`, `LARGE_INTEGER_AS_TEXT`, `VERY_HIDDEN_DEGRADED`, `HIDDEN_FORCED_VISIBLE`, `CSV_SINGLE_TABLE`.

Errors: `400 INVALID_REQUEST`, `404 TABLE_NOT_FOUND/FILE_NOT_FOUND`, `409 RECOVERY_REQUIRED` is **not** raised (exports work in `recovered`), `422 LIMIT_EXCEEDED (excel_rows)`, `500 EXPORT_FAILED` (nothing served), `503 ENGINE_BUSY`.

### 2.19 `GET /workspaces/{id}/exports/{export_id}`
Same object as 2.18; `stale` recomputed against the current `workspace_rev`. `410 EXPORT_EXPIRED` after `EXPORT_TTL_S` (1 h) or `404 EXPORT_NOT_FOUND`.

### 2.20 `GET /workspaces/{id}/exports/{export_id}/artifacts/{artifact_id}` — **Download 3**
Streams the artifact. `Content-Type`: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` (XLSX) or `text/csv; charset=utf-8` (CSV); `Content-Disposition` with the artifact filename (RFC 5987); `X-Content-SHA256`. Errors: `404 ARTIFACT_NOT_FOUND`, `410 EXPORT_EXPIRED`.

### 2.21 `POST /shutdown`
Body: `{"confirm": true}` (required). Starts the graceful path (ARCHITECTURE §8.4): the workspace — originals, databases, log, exports — is **deleted**.
`202 {"status": "shutting_down", "deleting_workspace": true}`. Afterwards the engine stops answering.

---

## 3. Shared objects

### 3.1 Workspace object
```json
{
  "workspace_id": "…",
  "state": "active",
  "created_at": "…",
  "workspace_rev": 5,
  "recovery": null,
  "files": [ <file object §2.8> ],
  "limits": {
    "max_upload_bytes": 26214400, "max_rows_per_sheet": 100000, "max_tables": 25,
    "max_display_rows": 1000, "max_sql_chars": 100000, "query_timeout_s": 30, "execute_timeout_s": 60
  },
  "engine": {"engine_version": "1.0.0", "sqlite_version": "3.45.1", "python_version": "3.12.3"}
}
```
When `state = "recovered"`, `recovery` is:
```json
{
  "detected_at": "…",
  "integrity": {"source": "ok", "working": "ok", "audit": "ok"},
  "reconciled": [ {"seq": 21, "kind": "execute", "resolution": "interrupted"} ],
  "anomalies": [],
  "can_resume": true
}
```

---

## 4. Endpoint summary

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/health` | no | Liveness/version |
| GET | `/workspaces` | yes | Find the current workspace (0 or 1) |
| POST | `/workspaces` | yes | Create (optionally replace) |
| GET | `/workspaces/{id}` | yes | Workspace state |
| DELETE | `/workspaces/{id}?confirm=true` | yes | Delete / discard |
| POST | `/workspaces/{id}/resume` | yes | Leave recovered state |
| POST | `/workspaces/{id}/reset` | yes | Restore working data |
| POST | `/workspaces/{id}/files` | yes | Upload original |
| POST | `/workspaces/{id}/files/{file_id}/import` | yes | Import to tables |
| GET | `/workspaces/{id}/files` | yes | List files |
| GET | `/workspaces/{id}/files/{file_id}/original` | yes | **Download 1** |
| GET | `/workspaces/{id}/tables` | yes | Schema list |
| GET | `/workspaces/{id}/tables/{table_name}/preview` | yes | Bounded preview |
| POST | `/workspaces/{id}/query` | yes | Read-only SQL |
| POST | `/workspaces/{id}/execute` | yes | INSERT/UPDATE/DELETE |
| GET | `/workspaces/{id}/log` | yes | Activity JSON |
| GET | `/workspaces/{id}/log.md` | yes | **Download 2** |
| POST | `/workspaces/{id}/exports` | yes | Create modified output |
| GET | `/workspaces/{id}/exports/{export_id}` | yes | Export metadata |
| GET | `/workspaces/{id}/exports/{export_id}/artifacts/{artifact_id}` | yes | **Download 3** |
| POST | `/shutdown` | yes | Graceful shutdown + workspace deletion |

**Changes from the Round 3 list, with reasons:** added `GET /workspaces` (refresh recovery), `POST …/files/{id}/import` (store original before parsing; retry without re-upload), `POST …/resume` (interrupted-session recovery), `GET …/log` (in-app activity panel), `POST /shutdown` (UI-initiated graceful close), export `artifacts` (per-file mode yields several files without a zip), `status` fields (future async without breaking change).
