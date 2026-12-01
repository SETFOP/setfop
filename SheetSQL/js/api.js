/**
 * SheetSQL V1 — HTTP API Client Module
 * Centralizes all fetch calls and enforces same-origin local mode safety.
 * Never touches the DOM or logs authentication tokens.
 */

const TOKEN_STORAGE_KEY = "sheetsql.v1.token";
const API_BASE = "/api/v1";

export class ApiError extends Error {
  constructor({
    code = "REQUEST_FAILED",
    message = "Request failed",
    status = 0,
    detail = {},
    position = null,
    audit_seq = null
  }) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.detail = detail ?? {};
    this.position = position ?? null;
    this.audit_seq = audit_seq ?? null;
  }
}

export function isLocalHost(hostname = window.location.hostname) {
  return hostname === "127.0.0.1" || hostname === "localhost";
}

export function getStoredToken() {
  try {
    const val = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
    return typeof val === "string" && val.trim().length > 0 ? val.trim() : null;
  } catch {
    return null;
  }
}

export function setStoredToken(token) {
  try {
    if (typeof token === "string" && token.trim().length > 0) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token.trim());
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota or restricted context errors
  }
}

export function clearStoredToken() {
  try {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

function assertLocalMode() {
  if (!isLocalHost()) {
    throw new ApiError({
      code: "SHELL_MODE_DISABLED",
      message:
        "Static shell mode does not connect to a local SheetSQL engine.",
      status: 0
    });
  }
}

function buildHeaders({ requireAuth = true, contentType = null } = {}) {
  const headers = new Headers();
  if (contentType) {
    headers.set("Content-Type", contentType);
  }
  if (requireAuth) {
    const token = getStoredToken();
    if (!token) {
      throw new ApiError({
        code: "UNAUTHORIZED",
        message: "Owner token is required.",
        status: 401
      });
    }
    headers.set("Authorization", `Bearer ${token}`);
  }
  return headers;
}

async function parseErrorResponse(response) {
  let payload = null;
  try {
    const contentType = response.headers.get("Content-Type") || "";
    if (contentType.includes("application/json")) {
      payload = await response.json();
    } else {
      const text = await response.text();
      if (text) {
        try {
          payload = JSON.parse(text);
        } catch {
          payload = { message: text.slice(0, 500) };
        }
      }
    }
  } catch {
    payload = null;
  }

  const envelope = payload?.error && typeof payload.error === "object"
    ? payload.error
    : payload;

  return new ApiError({
    code:
      envelope?.code ||
      (response.status === 401
        ? "UNAUTHORIZED"
        : response.status === 503
        ? "ENGINE_BUSY"
        : `HTTP_${response.status}`),
    message:
      envelope?.message ||
      response.statusText ||
      `Request failed with status ${response.status}`,
    status: response.status,
    detail: envelope?.detail ?? {},
    position: envelope?.position ?? null,
    audit_seq: envelope?.audit_seq ?? null
  });
}

async function requestJson(
  path,
  { method = "GET", body = undefined, requireAuth = true, signal = undefined } = {}
) {
  assertLocalMode();

  const hasBody = body !== undefined;
  const headers = buildHeaders({
    requireAuth,
    contentType: hasBody ? "application/json" : null
  });

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: hasBody ? JSON.stringify(body) : undefined,
      cache: "no-store",
      credentials: "same-origin",
      signal
    });
  } catch (err) {
    if (err instanceof ApiError) {
      throw err;
    }
    throw new ApiError({
      code: "ENGINE_UNREACHABLE",
      message: "Unable to reach local SheetSQL engine.",
      status: 0
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  if (response.status === 204) {
    return null;
  }

  return response.json();
}

async function requestBlob(
  path,
  { method = "GET", body = undefined, requireAuth = true, signal = undefined } = {}
) {
  assertLocalMode();

  const hasBody = body !== undefined;
  const headers = buildHeaders({
    requireAuth,
    contentType: hasBody ? "application/json" : null
  });

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: hasBody ? JSON.stringify(body) : undefined,
      cache: "no-store",
      credentials: "same-origin",
      signal
    });
  } catch (err) {
    if (err instanceof ApiError) {
      throw err;
    }
    throw new ApiError({
      code: "ENGINE_UNREACHABLE",
      message: "Unable to reach local SheetSQL engine.",
      status: 0
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  const blob = await response.blob();
  return {
    blob,
    headers: {
      contentType: response.headers.get("Content-Type") || "",
      contentDisposition: response.headers.get("Content-Disposition") || "",
      sha256: response.headers.get("X-Content-SHA256") || ""
    }
  };
}

// 2.1 GET /health (no auth)
export async function getHealth(signal = undefined) {
  assertLocalMode();

  let response;
  try {
    response = await fetch(`${API_BASE}/health`, {
      method: "GET",
      headers: buildHeaders({ requireAuth: false }),
      cache: "no-store",
      credentials: "same-origin",
      signal
    });
  } catch {
    throw new ApiError({
      code: "ENGINE_UNREACHABLE",
      message: "Local engine not reachable.",
      status: 0
    });
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok) {
    throw new ApiError({
      code: data?.error?.code || data?.code || "ENGINE_UNAVAILABLE",
      message:
        data?.error?.message ||
        data?.message ||
        (data?.status === "shutting_down"
          ? "Local engine is shutting down."
          : `Health check failed (${response.status})`),
      status: response.status,
      detail: data ?? {}
    });
  }

  return data;
}

// 2.2 GET /workspaces
export function listWorkspaces() {
  return requestJson("/workspaces", { method: "GET", requireAuth: true });
}

// 2.3 POST /workspaces
export function createWorkspace({ replace = false } = {}) {
  return requestJson("/workspaces", {
    method: "POST",
    body: { replace: Boolean(replace) },
    requireAuth: true
  });
}

// 2.4 GET /workspaces/{id}
export function getWorkspace(workspaceId) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}`, {
    method: "GET",
    requireAuth: true
  });
}

// 2.5 DELETE /workspaces/{id}?confirm=true
export function deleteWorkspace(workspaceId, { confirm = true } = {}) {
  const qs = new URLSearchParams({ confirm: String(Boolean(confirm)) });
  return requestJson(
    `/workspaces/${encodeURIComponent(workspaceId)}?${qs.toString()}`,
    {
      method: "DELETE",
      requireAuth: true
    }
  );
}

// 2.6 POST /workspaces/{id}/resume
export function resumeWorkspace(workspaceId) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/resume`, {
    method: "POST",
    requireAuth: true
  });
}

// 2.7 POST /workspaces/{id}/reset
export function resetWorkspace(workspaceId, { confirm = true } = {}) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/reset`, {
    method: "POST",
    body: { confirm: Boolean(confirm) },
    requireAuth: true
  });
}

// 2.8 POST /workspaces/{id}/files?filename=...&confirm_duplicate=...
export async function uploadFile(
  workspaceId,
  file,
  { confirmDuplicate = false } = {}
) {
  assertLocalMode();
  if (!file) {
    throw new ApiError({
      code: "INVALID_REQUEST",
      message: "No file selected for upload.",
      status: 400
    });
  }

  const headers = buildHeaders({
    requireAuth: true,
    contentType: "application/octet-stream"
  });

  const qs = new URLSearchParams({
    filename: file.name,
    confirm_duplicate: String(Boolean(confirmDuplicate))
  });

  let response;
  try {
    response = await fetch(
      `${API_BASE}/workspaces/${encodeURIComponent(workspaceId)}/files?${qs.toString()}`,
      {
        method: "POST",
        headers,
        body: file,
        cache: "no-store",
        credentials: "same-origin"
      }
    );
  } catch (err) {
    if (err instanceof ApiError) {
      throw err;
    }
    throw new ApiError({
      code: "ENGINE_UNREACHABLE",
      message: "Upload failed because the local engine is unreachable.",
      status: 0
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  return response.json();
}

// 2.9 POST /workspaces/{id}/files/{file_id}/import
export function importFile(workspaceId, fileId, options = {}) {
  return requestJson(
    `/workspaces/${encodeURIComponent(workspaceId)}/files/${encodeURIComponent(fileId)}/import`,
    {
      method: "POST",
      body: options,
      requireAuth: true
    }
  );
}

// 2.10 GET /workspaces/{id}/files
export function listFiles(workspaceId) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/files`, {
    method: "GET",
    requireAuth: true
  });
}

// 2.11 GET /workspaces/{id}/files/{file_id}/original
export function downloadOriginalFile(workspaceId, fileId) {
  return requestBlob(
    `/workspaces/${encodeURIComponent(workspaceId)}/files/${encodeURIComponent(fileId)}/original`,
    {
      method: "GET",
      requireAuth: true
    }
  );
}

// 2.12 GET /workspaces/{id}/tables
export function listTables(workspaceId) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/tables`, {
    method: "GET",
    requireAuth: true
  });
}

// 2.13 GET /workspaces/{id}/tables/{table_name}/preview
export function previewTable(
  workspaceId,
  tableName,
  { limit = 100, offset = 0, source = false } = {}
) {
  const qs = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
    source: String(Boolean(source))
  });
  return requestJson(
    `/workspaces/${encodeURIComponent(workspaceId)}/tables/${encodeURIComponent(tableName)}/preview?${qs.toString()}`,
    {
      method: "GET",
      requireAuth: true
    }
  );
}

// 2.14 POST /workspaces/{id}/query
export function runQuery(workspaceId, { sql, limit = 1000 } = {}) {
  const body = { sql };
  if (typeof limit === "number") {
    body.limit = limit;
  }
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/query`, {
    method: "POST",
    body,
    requireAuth: true
  });
}

// 2.15 POST /workspaces/{id}/execute
export function executeStatement(workspaceId, { sql } = {}) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/execute`, {
    method: "POST",
    body: { sql },
    requireAuth: true
  });
}

// 2.16 GET /workspaces/{id}/log
export function getActivityLog(workspaceId, { afterSeq = 0, limit = 200 } = {}) {
  const qs = new URLSearchParams({
    after_seq: String(afterSeq),
    limit: String(limit)
  });
  return requestJson(
    `/workspaces/${encodeURIComponent(workspaceId)}/log?${qs.toString()}`,
    {
      method: "GET",
      requireAuth: true
    }
  );
}

// 2.17 GET /workspaces/{id}/log.md
export function downloadMarkdownLog(workspaceId, { redact = false } = {}) {
  const qs = new URLSearchParams({
    redact: String(Boolean(redact))
  });
  return requestBlob(
    `/workspaces/${encodeURIComponent(workspaceId)}/log.md?${qs.toString()}`,
    {
      method: "GET",
      requireAuth: true
    }
  );
}

// 2.18 POST /workspaces/{id}/exports
export function createExport(workspaceId, payload) {
  return requestJson(`/workspaces/${encodeURIComponent(workspaceId)}/exports`, {
    method: "POST",
    body: payload,
    requireAuth: true
  });
}

// 2.19 GET /workspaces/{id}/exports/{export_id}
export function getExport(workspaceId, exportId) {
  return requestJson(
    `/workspaces/${encodeURIComponent(workspaceId)}/exports/${encodeURIComponent(exportId)}`,
    {
      method: "GET",
      requireAuth: true
    }
  );
}

// 2.20 GET /workspaces/{id}/exports/{export_id}/artifacts/{artifact_id}
export function downloadExportArtifact(workspaceId, exportId, artifactId) {
  return requestBlob(
    `/workspaces/${encodeURIComponent(workspaceId)}/exports/${encodeURIComponent(exportId)}/artifacts/${encodeURIComponent(artifactId)}`,
    {
      method: "GET",
      requireAuth: true
    }
  );
}

// 2.21 POST /shutdown
export function shutdownEngine({ confirm = true } = {}) {
  return requestJson("/shutdown", {
    method: "POST",
    body: { confirm: Boolean(confirm) },
    requireAuth: true
  });
}
