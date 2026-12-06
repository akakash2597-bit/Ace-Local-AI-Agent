(function (global) {
  "use strict";

  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function renderTaskDashboardCard(containerEl, goals) {
    if (!containerEl) return;
    const wrap = document.createElement("details");
    wrap.className = "dev-card";
    // Hidden / collapsed by default as required
    wrap.open = false;

    const latest = Array.isArray(goals) && goals.length ? goals[0] : null;
    const summary = document.createElement("summary");
    summary.style.cssText = "cursor:pointer;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:var(--text-muted);list-style:none;";
    summary.textContent = latest
      ? `▸ Autonomous Task Dashboard (${latest.completion_percent || 0}%)`
      : "▸ Autonomous Task Dashboard (Idle)";
    wrap.appendChild(summary);

    const body = document.createElement("div");
    body.style.cssText = "display:flex;flex-direction:column;gap:8px;margin-top:8px;";

    if (!latest) {
      body.innerHTML = '<div style="font-size:12px;color:var(--text-muted);">No autonomous goals executed yet.</div>';
    } else {
      const completed = Array.isArray(latest.completed_nodes) ? latest.completed_nodes : [];
      const pending = Array.isArray(latest.pending_nodes) ? latest.pending_nodes : [];
      const elapsedSec = (Number(latest.elapsed_ms || 0) / 1000).toFixed(2);
      body.innerHTML =
        `<div style="font-size:12.5px;font-weight:600;">Goal: ${esc(latest.goal_text)}</div>` +
        `<div class="progress-track"><div class="progress-fill" style="width:${Number(latest.completion_percent || 0)}%"></div></div>` +
        `<div class="dev-grid">` +
        `  <div class="metric-box"><div class="metric-label">Completion</div><div class="metric-val">${latest.completion_percent || 0}% (${latest.status})</div></div>` +
        `  <div class="metric-box"><div class="metric-label">Elapsed / Retries</div><div class="metric-val">${elapsedSec}s / ${latest.retries || 0}</div></div>` +
        `  <div class="metric-box"><div class="metric-label">Current Task</div><div class="metric-val">${esc(latest.current_node || "None")}</div></div>` +
        `  <div class="metric-box"><div class="metric-label">Completed / Pending</div><div class="metric-val">${completed.length} / ${pending.length}</div></div>` +
        `</div>` +
        `<div style="font-size:11.5px;color:var(--text-muted);"><strong>Completed:</strong> ${esc(completed.join(", ") || "None")}</div>` +
        `<div style="font-size:11.5px;color:var(--text-muted);"><strong>Pending:</strong> ${esc(pending.join(", ") || "None")}</div>` +
        `<div style="display:flex;gap:6px;">` +
        `  <button type="button" id="taskUndoBtn" class="doc-btn">Undo Step</button>` +
        `  <button type="button" id="taskResumeBtn" class="doc-btn primary">Resume Goal</button>` +
        `</div>`;

      body.querySelector("#taskUndoBtn")?.addEventListener("click", async () => {
        await fetch(`/api/autonomous/goals/${encodeURIComponent(latest.goal_id)}/undo`, { method: "POST" });
        if (typeof global.refreshDevDashboard === "function") global.refreshDevDashboard();
      });
      body.querySelector("#taskResumeBtn")?.addEventListener("click", async () => {
        await fetch(`/api/autonomous/goals/${encodeURIComponent(latest.goal_id)}/resume`, { method: "POST" });
        if (typeof global.refreshDevDashboard === "function") global.refreshDevDashboard();
      });
    }

    wrap.appendChild(body);
    containerEl.appendChild(wrap);
  }

  global.AceTaskDashboard = { renderTaskDashboardCard };
})(window);
