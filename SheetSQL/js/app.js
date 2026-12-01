/**
 * SheetSQL V1 — Application Entrypoint & Controller
 * Detects shell vs. local mode, manages session token, polls /health in local mode,
 * coordinates state.js, api.js, and render.js, and wires DOM events.
 */

import {
  ApiError,
  isLocalHost,
  getStoredToken,
  setStoredToken,
  clearStoredToken,
  getHealth,
  listWorkspaces,
  getWorkspace,
  listTables,
  getActivityLog,
  runQuery,
  executeStatement,
  uploadFile
} from "./api.js";

import {
  getState,
  subscribe,
  setMode,
  setLifecycle,
  setHasToken,
  updateEngineState,
  setWorkspaceData,
  setTables,
  updateQueryState,
  updateUploadState,
  appendActivityEvents,
  updateActivityState,
  updateBannerAndNotice,
  setLastError
} from "./state.js";

import { renderAll } from "./render.js";

const HEALTH_POLL_INTERVAL_MS = 5000;

let healthTimerId = null;
let isSyncing = false;

function queryDom() {
  return {
    body: document.body,
    modeBanner: document.getElementById("mode-banner"),
    modePill: document.getElementById("mode-pill"),
    modeBannerText: document.getElementById("mode-banner-text"),
    statusIndicator: document.querySelector("#workspace-status .status-indicator"),
    statusValue: document.getElementById("workspace-status-value"),
    engineNotice: document.getElementById("engine-notice"),
    noticeTitle: document.getElementById("engine-notice-title-text"),
    noticeBody: document.getElementById("engine-notice-text"),
    uploadBadge: document.getElementById("upload-panel-badge"),
    uploadDropzone: document.getElementById("upload-dropzone"),
    fileInput: document.getElementById("spreadsheet-file-input"),
    fileLabelBtn: document.querySelector('label[for="spreadsheet-file-input"]'),
    uploadNote: document.getElementById("upload-status-note"),
    schemaCount: document.getElementById("schema-table-count"),
    schemaContainer: document.getElementById("schema-container"),
    sqlBadge: document.getElementById("sql-mode-badge"),
    sqlTextarea: document.getElementById("sql-query-input"),
    runSqlBtn: document.getElementById("run-sql-btn"),
    sqlDialectNote: document.getElementById("sql-dialect-note"),
    sqlExecutionNote: document.getElementById("sql-execution-note"),
    resultsCount: document.getElementById("results-row-count"),
    resultsContainer: document.getElementById("results-container"),
    activityBadge: document.getElementById("activity-badge"),
    activityList: document.getElementById("activity-list"),
    footerStatus: document.getElementById("footer-status")
  };
}

function applyOfflineShellCopy() {
  setLifecycle("offline");
  updateBannerAndNotice({
    statusBanner: {
      tone: "warn",
      pillText: "Engine Offline",
      message:
        "Running in static shell mode. The local WSL engine is not used on public static pages; run SheetSQL locally on http://127.0.0.1:8765/ to use a workspace."
    },
    notice: {
      tone: "warn",
      title: "Engine Unavailable in Static Shell",
      body: "Static pages do not run the local engine. When running locally against http://127.0.0.1:8765/, start the engine and provide your owner token to initialize or attach to a workspace."
    }
  });
}

function applyEngineOfflineCopy(detailMessage = null) {
  setLifecycle("offline");
  updateBannerAndNotice({
    statusBanner: {
      tone: "warn",
      pillText: "Engine Offline",
      message:
        detailMessage ||
        "Local engine not detected at 127.0.0.1:8765. Start the local WSL engine to work with a workspace, or inspect the README for local startup."
    },
    notice: {
      tone: "warn",
      title: "Local Engine Not Running",
      body: "Start the local FastAPI engine on 127.0.0.1:8765 in WSL and ensure a valid owner token is available in this browser session."
    }
  });
}

function applyNeedsTokenCopy(reasonMessage = null) {
  setLifecycle("needs_token");
  updateBannerAndNotice({
    statusBanner: {
      tone: "info",
      pillText: "Token Required",
      message:
        reasonMessage ||
        "Local engine is reachable, but no valid owner token is set for this browser session."
    },
    notice: {
      tone: "info",
      title: "Owner Token Required",
      body: "Set your SheetSQL owner token in session storage (sheetsql.v1.token) to authenticate with the local engine at http://127.0.0.1:8765/."
    }
  });
}

function applyWorkspaceStateCopy(ws) {
  if (!ws) {
    setLifecycle("no_workspace");
    updateBannerAndNotice({
      statusBanner: {
        tone: "info",
        pillText: "No Workspace",
        message:
          "Connected to local engine on 127.0.0.1:8765. No active workspace is currently initialized."
      },
      notice: {
        tone: "info",
        title: "No Active Workspace",
        body: "Local engine is online and authenticated. Initialize a workspace to upload spreadsheets and execute SQL statements."
      }
    });
    return;
  }

  if (ws.state === "recovered") {
    setLifecycle("recovered");
    updateBannerAndNotice({
      statusBanner: {
        tone: "warn",
        pillText: "Recovered",
        message: `Workspace ${ws.workspace_id} is in recovered state after an unclean shutdown. Reads and logs are available; mutations require resume.`
      },
      notice: {
        tone: "warn",
        title: "Workspace Recovered",
        body: "An interrupted prior session was detected. Review recovery details and resume the workspace before making changes."
      }
    });
    return;
  }

  setLifecycle("active");
  updateBannerAndNotice({
    statusBanner: {
      tone: "active",
      pillText: "Engine Active",
      message: `Connected to local engine on 127.0.0.1:8765 · Workspace ${ws.workspace_id} (active)`
    },
    notice: {
      tone: "active",
      title: "Local Engine Connected",
      body: "Connected to the local SheetSQL engine. All data and SQL operations remain on your local machine."
    }
  });
}

async function syncWorkspaceDetails(workspaceId) {
  const wsDetail = await getWorkspace(workspaceId);
  setWorkspaceData(wsDetail);
  applyWorkspaceStateCopy(wsDetail);

  try {
    const tablesRes = await listTables(workspaceId);
    setTables(tablesRes?.tables ?? [], tablesRes?.workspace_rev ?? null);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      throw err;
    }
    setTables([]);
  }

  try {
    const stateSnapshot = getState();
    const logRes = await getActivityLog(workspaceId, {
      afterSeq: stateSnapshot.activity.nextAfterSeq || 0,
      limit: 200
    });
    appendActivityEvents(
      logRes?.events ?? [],
      logRes?.next_after_seq ?? null,
      logRes?.workspace_rev ?? null
    );
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      throw err;
    }
    updateActivityState({ error: err });
  }
}

async function pollHealthAndSync() {
  if (getState().mode !== "local" || isSyncing) {
    return;
  }
  isSyncing = true;

  try {
    const health = await getHealth();
    updateEngineState({
      reachable: true,
      status: health?.status || "ok",
      engineVersion: health?.engine_version || null,
      apiVersion: health?.api_version || null,
      lastCheckedAt: new Date().toISOString()
    });

    if (health?.status === "shutting_down") {
      setWorkspaceData(null);
      applyEngineOfflineCopy("Local engine is shutting down.");
      return;
    }

    const token = getStoredToken();
    setHasToken(Boolean(token));
    if (!token) {
      setWorkspaceData(null);
      applyNeedsTokenCopy();
      return;
    }

    const wsListRes = await listWorkspaces();
    const workspaces = Array.isArray(wsListRes?.workspaces)
      ? wsListRes.workspaces
      : [];

    if (workspaces.length === 0) {
      setWorkspaceData(null);
      applyWorkspaceStateCopy(null);
      return;
    }

    await syncWorkspaceDetails(workspaces[0].workspace_id);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      clearStoredToken();
      setHasToken(false);
      setWorkspaceData(null);
      applyNeedsTokenCopy(
        "Stored owner token was rejected by the local engine (401 Unauthorized)."
      );
      return;
    }

    updateEngineState({
      reachable: false,
      status: err instanceof ApiError && err.status === 503 ? "shutting_down" : "offline",
      lastCheckedAt: new Date().toISOString()
    });
    setWorkspaceData(null);
    applyEngineOfflineCopy(
      err instanceof ApiError ? err.message : null
    );
  } finally {
    isSyncing = false;
  }
}

function startHealthPolling() {
  if (healthTimerId !== null) {
    window.clearInterval(healthTimerId);
    healthTimerId = null;
  }
  pollHealthAndSync();
  healthTimerId = window.setInterval(() => {
    pollHealthAndSync();
  }, HEALTH_POLL_INTERVAL_MS);
}

async function handleRunSql(dom) {
  const state = getState();
  const sql = (dom.sqlTextarea ? dom.sqlTextarea.value : state.query.sql || "").trim();
  const workspaceId = state.workspace.id;

  if (!workspaceId) {
    return;
  }

  if (!sql) {
    updateQueryState({
      error: {
        code: "INVALID_REQUEST",
        message: "Enter a SQL statement before running."
      },
      result: null
    });
    return;
  }

  updateQueryState({ sql, running: true, error: null });

  try {
    const res = await runQuery(workspaceId, { sql, limit: 1000 });
    updateQueryState({
      running: false,
      result: res,
      error: null
    });
    setLastError(null);
    await pollHealthAndSync();
  } catch (err) {
    if (
      err instanceof ApiError &&
      err.code === "WRITE_REQUIRES_EXECUTE" &&
      state.lifecycle === "active"
    ) {
      const confirmed = window.confirm(
        "This statement modifies working data. Execute it on working tables?"
      );
      if (confirmed) {
        try {
          const execRes = await executeStatement(workspaceId, { sql });
          updateQueryState({
            running: false,
            error: null,
            result: {
              columns: [
                { name: "status", decltype: "TEXT" },
                { name: "rows_affected", decltype: "INTEGER" },
                { name: "audit_seq", decltype: "INTEGER" }
              ],
              rows: [
                [
                  execRes?.status ?? "committed",
                  execRes?.rows_affected ?? 0,
                  execRes?.audit_seq ?? null
                ]
              ],
              row_count: 1,
              truncated: false,
              truncated_reason: null,
              elapsed_ms: execRes?.elapsed_ms ?? null,
              tables_read: execRes?.tables_read ?? [],
              audit_seq: execRes?.audit_seq ?? null,
              workspace_rev: execRes?.workspace_rev ?? state.workspace.workspaceRev
            }
          });
          setLastError(null);
          await pollHealthAndSync();
          return;
        } catch (execErr) {
          updateQueryState({
            running: false,
            result: null,
            error: {
              code: execErr instanceof ApiError ? execErr.code : "EXECUTE_ERROR",
              message:
                execErr instanceof ApiError
                  ? execErr.message
                  : "Execution failed."
            }
          });
          setLastError(execErr);
          return;
        }
      }
    }

    updateQueryState({
      running: false,
      result: null,
      error: {
        code: err instanceof ApiError ? err.code : "QUERY_ERROR",
        message:
          err instanceof ApiError ? err.message : "Query failed."
      }
    });
    setLastError(err);
  }
}

async function handleFileSelected(file) {
  const state = getState();
  const workspaceId = state.workspace.id;
  if (!file || !workspaceId || state.lifecycle !== "active") {
    return;
  }

  updateUploadState({
    uploading: true,
    selectedFileName: file.name,
    error: null
  });

  try {
    await uploadFile(workspaceId, file, { confirmDuplicate: false });
    updateUploadState({
      uploading: false,
      error: null
    });
    await pollHealthAndSync();
  } catch (err) {
    updateUploadState({
      uploading: false,
      error: {
        code: err instanceof ApiError ? err.code : "UPLOAD_ERROR",
        message:
          err instanceof ApiError ? err.message : "File upload failed."
      }
    });
    setLastError(err);
  }
}

function bindEvents(dom) {
  if (dom.sqlTextarea) {
    dom.sqlTextarea.addEventListener("input", (event) => {
      updateQueryState({ sql: event.target.value });
    });
  }

  if (dom.runSqlBtn) {
    dom.runSqlBtn.addEventListener("click", () => {
      handleRunSql(dom);
    });
  }

  if (dom.fileInput) {
    dom.fileInput.addEventListener("change", (event) => {
      const file = event.target.files && event.target.files[0];
      if (file) {
        handleFileSelected(file);
      }
      event.target.value = "";
    });
  }

  window.addEventListener("storage", (event) => {
    if (event.key === "sheetsql.v1.token" && getState().mode === "local") {
      setHasToken(Boolean(getStoredToken()));
      pollHealthAndSync();
    }
  });
}

function init() {
  const dom = queryDom();

  subscribe((nextState) => {
    renderAll(nextState, dom);
  });

  bindEvents(dom);

  if (!isLocalHost()) {
    setMode("shell");
    setHasToken(false);
    applyOfflineShellCopy();
    renderAll(getState(), dom);
    return;
  }

  setMode("local");
  setHasToken(Boolean(getStoredToken()));
  renderAll(getState(), dom);
  startHealthPolling();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init, { once: true });
} else {
  init();
}