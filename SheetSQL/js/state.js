/**
 * SheetSQL V1 — Application State Module
 * Holds in-memory UI state and state transitions without touching the DOM or network.
 */

const VALID_MODES = Object.freeze(["shell", "local"]);
const VALID_LIFECYCLE_STATES = Object.freeze([
  "offline",
  "needs_token",
  "no_workspace",
  "active",
  "recovered"
]);

function createInitialState() {
  return {
    mode: "shell",
    lifecycle: "offline",
    hasToken: false,
    engine: {
      reachable: false,
      status: "offline",
      engineVersion: null,
      apiVersion: null,
      sqliteVersion: null,
      pythonVersion: null,
      lastCheckedAt: null
    },
    workspace: {
      id: null,
      state: null,
      createdAt: null,
      workspaceRev: 0,
      recovery: null,
      limits: null
    },
    files: [],
    tables: [],
    query: {
      sql: "",
      running: false,
      result: null,
      error: null
    },
    upload: {
      uploading: false,
      importing: false,
      selectedFileName: null,
      lastReport: null,
      error: null
    },
    activity: {
      events: [],
      nextAfterSeq: 0,
      loading: false,
      error: null
    },
    exports: {
      creating: false,
      latest: null,
      error: null
    },
    statusBanner: {
      tone: "warn",
      pillText: "Engine Offline",
      message:
        "Local engine not detected at 127.0.0.1:8765 or running in static shell mode. Start the local WSL engine to work with a workspace, or inspect the README for local startup."
    },
    notice: {
      tone: "warn",
      title: "Engine Unavailable in Static Shell",
      body: "Static pages do not run the local engine. When running locally against http://127.0.0.1:8765/, start the engine and provide your owner token to initialize or attach to a workspace."
    },
    busy: {
      mutating: false,
      label: null
    },
    lastError: null
  };
}

let currentState = createInitialState();
const listeners = new Set();

function notifyListeners() {
  const snapshot = getState();
  for (const listener of listeners) {
    listener(snapshot);
  }
}

export function getState() {
  return {
    ...currentState,
    engine: { ...currentState.engine },
    workspace: {
      ...currentState.workspace,
      recovery: currentState.workspace.recovery
        ? { ...currentState.workspace.recovery }
        : null,
      limits: currentState.workspace.limits
        ? { ...currentState.workspace.limits }
        : null
    },
    files: currentState.files.map((f) => ({ ...f })),
    tables: currentState.tables.map((t) => ({
      ...t,
      columns: Array.isArray(t.columns) ? t.columns.map((c) => ({ ...c })) : []
    })),
    query: {
      ...currentState.query,
      result: currentState.query.result ? { ...currentState.query.result } : null,
      error: currentState.query.error ? { ...currentState.query.error } : null
    },
    upload: {
      ...currentState.upload,
      lastReport: currentState.upload.lastReport
        ? { ...currentState.upload.lastReport }
        : null,
      error: currentState.upload.error ? { ...currentState.upload.error } : null
    },
    activity: {
      ...currentState.activity,
      events: currentState.activity.events.map((ev) => ({ ...ev })),
      error: currentState.activity.error ? { ...currentState.activity.error } : null
    },
    exports: {
      ...currentState.exports,
      latest: currentState.exports.latest ? { ...currentState.exports.latest } : null,
      error: currentState.exports.error ? { ...currentState.exports.error } : null
    },
    statusBanner: { ...currentState.statusBanner },
    notice: { ...currentState.notice },
    busy: { ...currentState.busy },
    lastError: currentState.lastError ? { ...currentState.lastError } : null
  };
}

export function subscribe(listener) {
  if (typeof listener !== "function") {
    throw new TypeError("State listener must be a function");
  }
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setMode(mode) {
  if (!VALID_MODES.includes(mode)) {
    throw new RangeError(`Invalid mode: ${mode}`);
  }
  currentState = {
    ...currentState,
    mode
  };
  notifyListeners();
}

export function setLifecycle(lifecycle) {
  if (!VALID_LIFECYCLE_STATES.includes(lifecycle)) {
    throw new RangeError(`Invalid lifecycle state: ${lifecycle}`);
  }
  currentState = {
    ...currentState,
    lifecycle
  };
  notifyListeners();
}

export function setHasToken(hasToken) {
  currentState = {
    ...currentState,
    hasToken: Boolean(hasToken)
  };
  notifyListeners();
}

export function updateEngineState(patch) {
  currentState = {
    ...currentState,
    engine: {
      ...currentState.engine,
      ...(patch && typeof patch === "object" ? patch : {})
    }
  };
  notifyListeners();
}

export function setWorkspaceData(workspaceObj) {
  if (!workspaceObj) {
    currentState = {
      ...currentState,
      workspace: {
        id: null,
        state: null,
        createdAt: null,
        workspaceRev: 0,
        recovery: null,
        limits: null
      },
      files: [],
      tables: [],
      activity: {
        ...currentState.activity,
        events: [],
        nextAfterSeq: 0,
        error: null
      }
    };
    notifyListeners();
    return;
  }

  const nextRev =
    typeof workspaceObj.workspace_rev === "number"
      ? workspaceObj.workspace_rev
      : currentState.workspace.workspaceRev;

  currentState = {
    ...currentState,
    workspace: {
      id: workspaceObj.workspace_id ?? null,
      state: workspaceObj.state ?? null,
      createdAt: workspaceObj.created_at ?? null,
      workspaceRev: nextRev,
      recovery: workspaceObj.recovery ?? null,
      limits: workspaceObj.limits ?? null
    },
    engine: {
      ...currentState.engine,
      sqliteVersion:
        workspaceObj.engine?.sqlite_version ?? currentState.engine.sqliteVersion,
      pythonVersion:
        workspaceObj.engine?.python_version ?? currentState.engine.pythonVersion,
      engineVersion:
        workspaceObj.engine?.engine_version ?? currentState.engine.engineVersion
    },
    files: Array.isArray(workspaceObj.files)
      ? workspaceObj.files
      : currentState.files
  };
  notifyListeners();
}

export function setTables(tables, workspaceRev = null) {
  currentState = {
    ...currentState,
    tables: Array.isArray(tables) ? tables : [],
    workspace: {
      ...currentState.workspace,
      workspaceRev:
        typeof workspaceRev === "number"
          ? workspaceRev
          : currentState.workspace.workspaceRev
    }
  };
  notifyListeners();
}

export function updateQueryState(patch) {
  const safePatch = patch && typeof patch === "object" ? patch : {};
  currentState = {
    ...currentState,
    query: {
      ...currentState.query,
      ...safePatch
    },
    workspace:
      typeof safePatch?.result?.workspace_rev === "number"
        ? {
            ...currentState.workspace,
            workspaceRev: safePatch.result.workspace_rev
          }
        : currentState.workspace
  };
  notifyListeners();
}

export function updateUploadState(patch) {
  const safePatch = patch && typeof patch === "object" ? patch : {};
  currentState = {
    ...currentState,
    upload: {
      ...currentState.upload,
      ...safePatch
    }
  };
  notifyListeners();
}

export function appendActivityEvents(
  events,
  nextAfterSeq = null,
  workspaceRev = null
) {
  const incoming = Array.isArray(events) ? events : [];
  const seenSeq = new Set(
    currentState.activity.events
      .map((e) => e?.seq)
      .filter((seq) => typeof seq === "number")
  );
  const merged = [...currentState.activity.events];

  for (const ev of incoming) {
    if (typeof ev?.seq === "number") {
      if (!seenSeq.has(ev.seq)) {
        seenSeq.add(ev.seq);
        merged.push(ev);
      }
    } else {
      merged.push(ev);
    }
  }

  currentState = {
    ...currentState,
    activity: {
      ...currentState.activity,
      events: merged,
      nextAfterSeq:
        typeof nextAfterSeq === "number"
          ? nextAfterSeq
          : currentState.activity.nextAfterSeq,
      error: null
    },
    workspace: {
      ...currentState.workspace,
      workspaceRev:
        typeof workspaceRev === "number"
          ? workspaceRev
          : currentState.workspace.workspaceRev
    }
  };
  notifyListeners();
}

export function updateActivityState(patch) {
  const safePatch = patch && typeof patch === "object" ? patch : {};
  currentState = {
    ...currentState,
    activity: {
      ...currentState.activity,
      ...safePatch
    }
  };
  notifyListeners();
}

export function updateBannerAndNotice({ statusBanner, notice } = {}) {
  currentState = {
    ...currentState,
    statusBanner:
      statusBanner && typeof statusBanner === "object"
        ? { ...currentState.statusBanner, ...statusBanner }
        : currentState.statusBanner,
    notice:
      notice && typeof notice === "object"
        ? { ...currentState.notice, ...notice }
        : currentState.notice
  };
  notifyListeners();
}

export function setLastError(err) {
  currentState = {
    ...currentState,
    lastError: err
      ? {
          code: err.code || "CLIENT_ERROR",
          message: err.message || "Unexpected error",
          status: err.status ?? null,
          audit_seq: err.audit_seq ?? null
        }
      : null
  };
  notifyListeners();
}