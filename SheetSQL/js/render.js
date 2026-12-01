/**
 * SheetSQL V1 — Safe DOM Rendering Module
 * Uses safe DOM creation and textContent only. Never uses innerHTML,
 * insertAdjacentHTML, eval, or inline event handlers.
 */

function clearElement(el) {
  if (!el) return;
  while (el.firstChild) {
    el.removeChild(el.firstChild);
  }
}

function formatCellValue(cell) {
  if (cell === null || cell === undefined) {
    return { text: "NULL", isNull: true, isSpecial: false };
  }
  if (typeof cell === "object") {
    if (Object.prototype.hasOwnProperty.call(cell, "$int")) {
      return { text: `$int(${cell.$int})`, isNull: false, isSpecial: true };
    }
    if (Object.prototype.hasOwnProperty.call(cell, "$real")) {
      return { text: `$real(${cell.$real})`, isNull: false, isSpecial: true };
    }
    if (Object.prototype.hasOwnProperty.call(cell, "$blob")) {
      const len = cell.$blob?.length ?? 0;
      return { text: `$blob(${len}B)`, isNull: false, isSpecial: true };
    }
    return { text: JSON.stringify(cell), isNull: false, isSpecial: true };
  }
  return { text: String(cell), isNull: false, isSpecial: false };
}

export function renderBannerAndNotice(state, dom) {
  const { statusBanner, notice, lifecycle, workspace } = state;

  if (dom.body) {
    dom.body.dataset.mode = state.mode;
    dom.body.dataset.workspaceState =
      lifecycle === "active" || lifecycle === "recovered" ? lifecycle : "offline";
  }

  if (dom.modeBanner) {
    dom.modeBanner.classList.remove("is-active", "is-info");
    if (statusBanner.tone === "active") {
      dom.modeBanner.classList.add("is-active");
    } else if (statusBanner.tone === "info") {
      dom.modeBanner.classList.add("is-info");
    }
    dom.modeBanner.dataset.status = statusBanner.tone;
  }

  if (dom.modePill) {
    dom.modePill.classList.remove("is-active", "is-info");
    if (statusBanner.tone === "active") {
      dom.modePill.classList.add("is-active");
    } else if (statusBanner.tone === "info") {
      dom.modePill.classList.add("is-info");
    }
    dom.modePill.dataset.status = statusBanner.tone;
    dom.modePill.textContent = statusBanner.pillText;
  }

  if (dom.modeBannerText) {
    dom.modeBannerText.textContent = statusBanner.message;
  }

  if (dom.statusIndicator) {
    dom.statusIndicator.classList.remove("is-active", "is-info");
    if (statusBanner.tone === "active") {
      dom.statusIndicator.classList.add("is-active");
    } else if (statusBanner.tone === "info") {
      dom.statusIndicator.classList.add("is-info");
    }
    dom.statusIndicator.dataset.status = statusBanner.tone;
  }

  if (dom.statusValue) {
    dom.statusValue.classList.remove("is-active", "is-info");
    if (statusBanner.tone === "active") {
      dom.statusValue.classList.add("is-active");
    } else if (statusBanner.tone === "info") {
      dom.statusValue.classList.add("is-info");
    }
    dom.statusValue.dataset.status = statusBanner.tone;

    if (lifecycle === "active") {
      dom.statusValue.textContent = "Active";
    } else if (lifecycle === "recovered") {
      dom.statusValue.textContent = "Recovered";
    } else if (lifecycle === "needs_token") {
      dom.statusValue.textContent = "Token Required";
    } else if (lifecycle === "no_workspace") {
      dom.statusValue.textContent = "No Workspace";
    } else {
      dom.statusValue.textContent = "Offline";
    }
  }

  if (dom.engineNotice) {
    dom.engineNotice.classList.remove("is-active", "is-info");
    if (notice.tone === "active") {
      dom.engineNotice.classList.add("is-active");
    } else if (notice.tone === "info") {
      dom.engineNotice.classList.add("is-info");
    }
    dom.engineNotice.dataset.status = notice.tone;
  }

  if (dom.noticeTitle) {
    dom.noticeTitle.textContent = notice.title;
  }

  if (dom.noticeBody) {
    dom.noticeBody.textContent = notice.body;
  }

  if (dom.footerStatus) {
    if (state.mode === "shell") {
      dom.footerStatus.textContent =
        "Static Shell Mode · Local engine required for SQL execution";
    } else if (workspace.id) {
      dom.footerStatus.textContent = `Local Engine · Workspace ${workspace.id.slice(0, 8)} (rev ${workspace.workspaceRev})`;
    } else {
      dom.footerStatus.textContent =
        "Local Engine · Local-First Spreadsheet-to-SQL Workbench";
    }
  }
}

export function renderUploadPanel(state, dom) {
  const canInteract =
    state.mode === "local" &&
    state.lifecycle === "active" &&
    !state.upload.uploading &&
    !state.upload.importing &&
    !state.busy.mutating;

  if (dom.uploadBadge) {
    dom.uploadBadge.classList.remove("is-active", "is-warn");
    if (state.upload.uploading || state.upload.importing) {
      dom.uploadBadge.classList.add("is-warn");
      dom.uploadBadge.textContent = state.upload.uploading
        ? "Uploading"
        : "Importing";
    } else if (canInteract) {
      dom.uploadBadge.classList.add("is-active");
      dom.uploadBadge.textContent = "Ready";
    } else {
      dom.uploadBadge.textContent = "Inactive";
    }
  }

  if (dom.uploadDropzone) {
    dom.uploadDropzone.classList.toggle("is-disabled", !canInteract);
    dom.uploadDropzone.dataset.disabled = String(!canInteract);
  }

  if (dom.fileInput) {
    dom.fileInput.disabled = !canInteract;
  }

  if (dom.fileLabelBtn) {
    dom.fileLabelBtn.setAttribute("aria-disabled", String(!canInteract));
    dom.fileLabelBtn.classList.toggle("is-disabled", !canInteract);
  }

  if (dom.uploadNote) {
    dom.uploadNote.classList.toggle("is-active", canInteract);
    dom.uploadNote.dataset.status = canInteract ? "active" : "offline";

    if (state.upload.error) {
      dom.uploadNote.textContent = `${state.upload.error.code}: ${state.upload.error.message}`;
    } else if (state.upload.selectedFileName) {
      dom.uploadNote.textContent = `Selected file: ${state.upload.selectedFileName}`;
    } else if (state.mode === "shell") {
      dom.uploadNote.textContent =
        "Spreadsheet upload is unavailable in static shell mode.";
    } else if (state.lifecycle === "recovered") {
      dom.uploadNote.textContent =
        "Workspace is in recovered state. Resume the workspace before uploading or importing files.";
    } else if (canInteract) {
      dom.uploadNote.textContent =
        "Choose a local spreadsheet (.xlsx, .xls, .csv, .ods) to upload.";
    } else {
      dom.uploadNote.textContent =
        "Spreadsheet upload is inactive until a local engine connection and active workspace are established.";
    }
  }
}

export function renderSchemaPanel(state, dom) {
  const tables = state.tables || [];

  if (dom.schemaCount) {
    const count = tables.length;
    dom.schemaCount.textContent = `${count} ${count === 1 ? "table" : "tables"}`;
  }

  if (!dom.schemaContainer) return;
  clearElement(dom.schemaContainer);

  if (tables.length === 0) {
    const p = document.createElement("p");
    p.textContent =
      state.mode === "shell"
        ? "No workspace tables loaded (static shell mode)."
        : "No workspace tables loaded.";
    dom.schemaContainer.appendChild(p);
    return;
  }

  const list = document.createElement("ul");
  list.className = "activity-list";

  for (const tbl of tables) {
    const item = document.createElement("li");
    item.className = "activity-item";

    const dot = document.createElement("span");
    dot.className = "activity-dot info";
    dot.setAttribute("aria-hidden", "true");

    const content = document.createElement("div");
    content.className = "activity-content";

    const title = document.createElement("span");
    title.className = "activity-title";
    title.textContent = tbl.table_name || "unnamed_table";

    const meta = document.createElement("span");
    meta.className = "activity-meta";
    const colCount = Array.isArray(tbl.columns) ? tbl.columns.length : 0;
    const rowCount =
      typeof tbl.rows_working === "number" ? tbl.rows_working : tbl.rows_source;
    const rowLabel = typeof rowCount === "number" ? `${rowCount} rows` : "rows unknown";
    meta.textContent = `${colCount} cols · ${rowLabel}`;

    content.appendChild(title);
    content.appendChild(meta);
    item.appendChild(dot);
    item.appendChild(content);
    list.appendChild(item);
  }

  dom.schemaContainer.appendChild(list);
}

export function renderSqlEditor(state, dom) {
  const canRun =
    state.mode === "local" &&
    (state.lifecycle === "active" || state.lifecycle === "recovered") &&
    !state.query.running &&
    !state.busy.mutating;

  if (dom.sqlBadge) {
    dom.sqlBadge.classList.remove("is-active", "is-warn");
    if (state.query.running) {
      dom.sqlBadge.classList.add("is-warn");
      dom.sqlBadge.textContent = "Running";
    } else if (state.mode === "local" && state.lifecycle === "active") {
      dom.sqlBadge.classList.add("is-active");
      dom.sqlBadge.textContent = "SQLite Ready";
    } else if (state.mode === "local" && state.lifecycle === "recovered") {
      dom.sqlBadge.classList.add("is-warn");
      dom.sqlBadge.textContent = "Read-Only Recovery";
    } else {
      dom.sqlBadge.textContent = "Engine Inactive";
    }
  }

  if (dom.sqlTextarea) {
    dom.sqlTextarea.disabled = !canRun;
    if (
      document.activeElement !== dom.sqlTextarea &&
      typeof state.query.sql === "string" &&
      dom.sqlTextarea.value !== state.query.sql
    ) {
      dom.sqlTextarea.value = state.query.sql;
    }
  }

  if (dom.runSqlBtn) {
    dom.runSqlBtn.disabled = !canRun;
    dom.runSqlBtn.setAttribute("aria-disabled", String(!canRun));
  }

  if (dom.sqlDialectNote) {
    if (state.engine.sqliteVersion) {
      dom.sqlDialectNote.textContent = `Engine: SQLite ${state.engine.sqliteVersion} (via local SheetSQL engine)`;
    } else {
      dom.sqlDialectNote.textContent =
        "Engine: SQLite (via local SheetSQL engine)";
    }
  }

  if (dom.sqlExecutionNote) {
    if (state.query.running) {
      dom.sqlExecutionNote.textContent = "Executing statement...";
    } else if (state.query.error) {
      dom.sqlExecutionNote.textContent = `${state.query.error.code}: ${state.query.error.message}`;
    } else if (state.query.result) {
      const ms =
        typeof state.query.result.elapsed_ms === "number"
          ? ` in ${state.query.result.elapsed_ms} ms`
          : "";
      dom.sqlExecutionNote.textContent = `Completed${ms}`;
    } else if (state.mode === "shell") {
      dom.sqlExecutionNote.textContent = "Unavailable in static shell mode";
    } else if (!canRun) {
      dom.sqlExecutionNote.textContent = "Unavailable while engine is offline";
    } else {
      dom.sqlExecutionNote.textContent = "Ready";
    }
  }
}

export function renderResults(state, dom) {
  const result = state.query.result;
  const err = state.query.error;

  if (dom.resultsCount) {
    if (result && typeof result.row_count === "number") {
      const count = result.row_count;
      const suffix = result.truncated ? " (truncated)" : "";
      dom.resultsCount.textContent = `${count} ${count === 1 ? "row" : "rows"}${suffix}`;
    } else {
      dom.resultsCount.textContent = "0 rows";
    }
  }

  if (!dom.resultsContainer) return;
  clearElement(dom.resultsContainer);

  if (err) {
    const box = document.createElement("div");
    box.className = "empty-state-box";
    const strong = document.createElement("strong");
    strong.textContent = err.code || "Query Error";
    box.appendChild(strong);
    box.appendChild(
      document.createTextNode(err.message || "Unable to complete statement.")
    );
    dom.resultsContainer.appendChild(box);
    return;
  }

  if (!result || !Array.isArray(result.columns)) {
    const box = document.createElement("div");
    box.className = "empty-state-box";
    const strong = document.createElement("strong");
    strong.textContent = "No query results";
    box.appendChild(strong);
    box.appendChild(
      document.createTextNode(
        state.mode === "shell"
          ? "Running in static shell mode. Start the local engine to run SQL queries."
          : "Connect to a running local engine and run a SQL query to view results."
      )
    );
    dom.resultsContainer.appendChild(box);
    return;
  }

  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headerRow = document.createElement("tr");

  for (const col of result.columns) {
    const th = document.createElement("th");
    th.textContent = col?.name ?? "";
    headerRow.appendChild(th);
  }
  thead.appendChild(headerRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const rows = Array.isArray(result.rows) ? result.rows : [];

  if (rows.length === 0) {
    const emptyTr = document.createElement("tr");
    const emptyTd = document.createElement("td");
    emptyTd.colSpan = Math.max(1, result.columns.length);
    emptyTd.textContent = "Statement returned 0 rows.";
    emptyTr.appendChild(emptyTd);
    tbody.appendChild(emptyTr);
  } else {
    for (const row of rows) {
      const tr = document.createElement("tr");
      for (let i = 0; i < result.columns.length; i += 1) {
        const td = document.createElement("td");
        const formatted = formatCellValue(Array.isArray(row) ? row[i] : null);
        td.textContent = formatted.text;
        if (formatted.isNull || formatted.isSpecial) {
          td.dataset.valueKind = formatted.isNull ? "null" : "special";
        }
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
  }

  table.appendChild(tbody);
  dom.resultsContainer.appendChild(table);
}

export function renderActivityLog(state, dom) {
  const events = state.activity.events || [];

  if (dom.activityBadge) {
    dom.activityBadge.textContent =
      events.length > 0 ? `Log (${events.length})` : "Log";
  }

  if (!dom.activityList) return;
  clearElement(dom.activityList);

  if (events.length === 0) {
    const item = document.createElement("li");
    item.className = "activity-item";

    const dot = document.createElement("span");
    dot.className =
      state.mode === "local" && state.engine.reachable
        ? "activity-dot neutral"
        : "activity-dot warn";
    dot.setAttribute("aria-hidden", "true");

    const content = document.createElement("div");
    content.className = "activity-content";

    const title = document.createElement("span");
    title.className = "activity-title";
    title.textContent =
      state.mode === "local" && state.engine.reachable
        ? "No workspace activity recorded yet"
        : "Local engine not connected";

    const meta = document.createElement("span");
    meta.className = "activity-meta";
    meta.textContent =
      state.mode === "local" && state.engine.reachable
        ? "Events will appear here as operations run"
        : "Activity log unavailable until engine is active";

    content.appendChild(title);
    content.appendChild(meta);
    item.appendChild(dot);
    item.appendChild(content);
    dom.activityList.appendChild(item);
    return;
  }

  const ordered = [...events].reverse();
  for (const ev of ordered) {
    const item = document.createElement("li");
    item.className = "activity-item";

    const dot = document.createElement("span");
    dot.className = "activity-dot";
    const kindStr = String(ev.kind || "");
    if (kindStr.includes("failed") || kindStr.includes("anomaly")) {
      dot.classList.add("warn");
    } else if (
      kindStr.includes("committed") ||
      kindStr.includes("started") ||
      kindStr.includes("resumed")
    ) {
      dot.classList.add("ok");
    } else {
      dot.classList.add("neutral");
    }
    dot.setAttribute("aria-hidden", "true");

    const content = document.createElement("div");
    content.className = "activity-content";

    const title = document.createElement("span");
    title.className = "activity-title";
    title.textContent = ev.kind || "event";

    const meta = document.createElement("span");
    meta.className = "activity-meta";
    const seqPart = typeof ev.seq === "number" ? `#${ev.seq}` : "";
    const tsPart = ev.ts ? String(ev.ts) : "";
    meta.textContent = [seqPart, tsPart].filter(Boolean).join(" · ");

    content.appendChild(title);
    content.appendChild(meta);
    item.appendChild(dot);
    item.appendChild(content);
    dom.activityList.appendChild(item);
  }
}

export function renderAll(state, dom) {
  renderBannerAndNotice(state, dom);
  renderUploadPanel(state, dom);
  renderSchemaPanel(state, dom);
  renderSqlEditor(state, dom);
  renderResults(state, dom);
  renderActivityLog(state, dom);
}