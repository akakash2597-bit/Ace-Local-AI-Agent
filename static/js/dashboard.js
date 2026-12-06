(function (global) {
  "use strict";

  const devBtn = document.getElementById("devBtn");
  const devDrawer = document.getElementById("devDrawer");
  const closeDevBtn = document.getElementById("closeDevBtn");
  const devBody = document.getElementById("devBody");
  let pollTimer = null;

  function renderDashboard(metrics, tasksData, execData, goalsData) {
    if (!devBody) return;
    const tasks = Array.isArray(tasksData.tasks) ? tasksData.tasks : [];
    const plugins = Array.isArray(metrics.plugins) ? metrics.plugins : [];
    const mcpServers = Array.isArray(metrics.mcp_servers) ? metrics.mcp_servers : [];
    const history = (execData && Array.isArray(execData.history)) ? execData.history : [];
    const analytics = (execData && execData.analytics) ? execData.analytics : {};
    const devOn = global.AceTimeline ? global.AceTimeline.isDevMode() : false;

    devBody.innerHTML = "";

    // 0. Developer Mode Toggle
    const modeCard = document.createElement("div");
    modeCard.className = "dev-card";
    modeCard.innerHTML =
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
      '  <div><div class="dev-section-title" style="margin:0;">Developer Mode Inspector</div>' +
      '  <div style="font-size:11.5px;color:var(--text-muted);">Show agent graph, execution tree & tokens inside Execution Details</div></div>' +
      `  <button type="button" id="toggleDevModeBtn" class="doc-btn ${devOn ? "primary" : ""}" style="flex:0 0 auto;padding:0 12px;">${devOn ? "Dev Mode: ON" : "Dev Mode: OFF"}</button>` +
      "</div>";
    devBody.appendChild(modeCard);
    modeCard.querySelector("#toggleDevModeBtn")?.addEventListener("click", () => {
      if (!global.AceTimeline) return;
      const next = !global.AceTimeline.isDevMode();
      global.AceTimeline.setDevMode(next);
      refreshDashboard();
    });

    // 1. Live System & Inference Metrics Grid
    const metricsCard = document.createElement("div");
    metricsCard.className = "dev-card";
    metricsCard.innerHTML =
      '<div class="dev-section-title">System & Inference Telemetry</div>' +
      '<div class="dev-grid">' +
      `  <div class="metric-box"><div class="metric-label">RAM Usage</div><div class="metric-val">${metrics.ram_used_gb}/${metrics.ram_total_gb} GB (${metrics.ram_percent}%)</div></div>` +
      `  <div class="metric-box"><div class="metric-label">CPU Load</div><div class="metric-val">${metrics.cpu_percent}%</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Active Model</div><div class="metric-val">${metrics.active_model || "ace:latest"}</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Inference Speed</div><div class="metric-val">${metrics.inference_speed_tps || 0} tok/s</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Model Latency</div><div class="metric-val">${metrics.model_latency_ms || 0} ms</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Startup Time</div><div class="metric-val">${metrics.startup_ms || 0} ms</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Current Agent</div><div class="metric-val">${metrics.current_agent || "idle"}</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Current Task</div><div class="metric-val">${metrics.current_task || "idle"}</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Queue Length</div><div class="metric-val">${metrics.queue_length || 0}</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Context / Conv</div><div class="metric-val">${metrics.context_size_tokens || 0} tok / ${metrics.conversation_size || 0}</div></div>` +
      "</div>" +
      `<div style="font-size:12px;color:var(--text-muted);margin-top:4px;">Active Tools: ${(metrics.current_tools || []).join(", ") || "none"}</div>`;
    devBody.appendChild(metricsCard);

    // 2. Background Tasks Queue
    const taskCard = document.createElement("div");
    taskCard.className = "dev-card";
    taskCard.innerHTML =
      '<div style="display:flex;justify-content:space-between;align-items:center;">' +
      '  <div class="dev-section-title" style="margin:0;">Background Task Queue</div>' +
      '  <button type="button" class="doc-btn primary" id="bgIndexPdfBtn" style="flex:0 0 auto;padding:0 10px;">Index PDFs</button>' +
      "</div>";

    const listEl = document.createElement("div");
    listEl.style.display = "flex";
    listEl.style.flexDirection = "column";
    listEl.style.gap = "8px";
    if (!tasks.length) {
      listEl.innerHTML = '<div style="font-size:12.5px;color:var(--text-muted);">No background jobs yet.</div>';
    } else {
      tasks.slice(0, 6).forEach((t) => {
        const row = document.createElement("div");
        row.style.fontSize = "12px";
        row.innerHTML =
          `<div style="display:flex;justify-content:space-between;gap:8px;margin-bottom:4px;">` +
          `  <span><strong>${t.title}</strong> (${t.status})</span>` +
          (t.status === "running" || t.status === "queued"
            ? `<button type="button" class="doc-btn danger" data-cancel="${t.id}">Cancel</button>`
            : `<span>${t.progress}%</span>`) +
          `</div>` +
          `<div class="progress-track"><div class="progress-fill" style="width:${t.progress}%"></div></div>`;
        listEl.appendChild(row);
      });
    }
    taskCard.appendChild(listEl);
    devBody.appendChild(taskCard);

    taskCard.querySelector("#bgIndexPdfBtn")?.addEventListener("click", async () => {
      await fetch("/api/tasks/submit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: "pdf_index", payload: "" }),
      });
      refreshDashboard();
    });

    taskCard.querySelectorAll("[data-cancel]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await fetch(`/api/tasks/${btn.getAttribute("data-cancel")}/cancel`, { method: "POST" });
        refreshDashboard();
      });
    });

    // 3. Plugins & Local MCP Servers
    const extCard = document.createElement("div");
    extCard.className = "dev-card";
    extCard.innerHTML =
      '<div class="dev-section-title">Plugins & Local MCP Registry</div>' +
      `<div style="font-size:12.5px;"><strong>Plugins (${plugins.length}):</strong> ${plugins.map((p) => `${p.name} v${p.version}`).join(", ") || "None"}</div>` +
      `<div style="font-size:12.5px;"><strong>MCP Servers (${mcpServers.length}):</strong> ${mcpServers.map((s) => `${s.name} [${s.status}]`).join(", ")}</div>`;
    devBody.appendChild(extCard);

    // 4. Workspace Intelligence Quick Query
    const wsCard = document.createElement("div");
    wsCard.className = "dev-card";
    wsCard.innerHTML =
      '<div class="dev-section-title">Workspace Intelligence Query</div>' +
      '<div style="display:flex;gap:6px;">' +
      '  <input id="wsQueryInput" type="text" placeholder="e.g. What imports requests?" style="flex:1;padding:6px 10px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:12.5px;" />' +
      '  <button type="button" id="wsQueryBtn" class="doc-btn primary" style="flex:0 0 auto;padding:0 12px;">Inspect</button>' +
      "</div>" +
      '<pre id="wsQueryResult" style="margin:0;white-space:pre-wrap;font-size:12px;color:var(--text-muted);"></pre>';
    devBody.appendChild(wsCard);

    wsCard.querySelector("#wsQueryBtn")?.addEventListener("click", async () => {
      const q = wsCard.querySelector("#wsQueryInput").value.trim();
      if (!q) return;
      const res = await fetch("/api/workspace/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q }),
      });
      const data = await res.json();
      wsCard.querySelector("#wsQueryResult").textContent = data.answer || data.error || "";
    });

    // 5. Execution History & Tool Analytics (Last 100 Requests)
    const histCard = document.createElement("div");
    histCard.className = "dev-card";
    const mostTools = (analytics.most_used_tools || []).slice(0, 4).map((t) => `${t.tool} (${t.count})`).join(", ") || "None";
    const slowest = analytics.slowest_tool ? `${analytics.slowest_tool.tool} (max ${analytics.slowest_tool.max_ms} ms)` : "None";
    histCard.innerHTML =
      '<div class="dev-section-title">Request History & Analytics (Last 100)</div>' +
      '<div class="dev-grid">' +
      `  <div class="metric-box"><div class="metric-label">Avg Latency</div><div class="metric-val">${analytics.average_latency_ms || 0} ms</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Success Rate</div><div class="metric-val">${analytics.success_rate_percent ?? 100}%</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Tracked Requests</div><div class="metric-val">${analytics.total_requests || 0}</div></div>` +
      `  <div class="metric-box"><div class="metric-label">Failed Requests</div><div class="metric-val">${(analytics.failed_requests || []).length}</div></div>` +
      "</div>" +
      `<div style="font-size:12px;color:var(--text-muted);"><strong>Most Used Tools:</strong> ${mostTools}</div>` +
      `<div style="font-size:12px;color:var(--text-muted);"><strong>Slowest Tool:</strong> ${slowest}</div>` +
      '<div id="execHistRows" style="display:flex;flex-direction:column;gap:4px;max-height:170px;overflow-y:auto;"></div>';
    devBody.appendChild(histCard);

    const histRows = histCard.querySelector("#execHistRows");
    if (histRows) {
      if (!history.length) {
        histRows.innerHTML = '<div style="font-size:12px;color:var(--text-muted);">No execution history recorded yet.</div>';
      } else {
        history.slice(0, 12).forEach((h) => {
          const item = document.createElement("div");
          item.style.cssText = "font-size:11.5px;padding:4px 6px;border-radius:6px;background:var(--surface);border:1px solid var(--border);display:flex;justify-content:space-between;gap:8px;";
          const icon = h.success ? "✅" : "❌";
          item.innerHTML =
            `<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${icon} ${h.intent} • ${(h.tools_used || []).join(", ") || "chat"}</span>` +
            `<span style="font-family:var(--font-mono);flex-shrink:0;">${Math.round(h.total_duration_ms || 0)} ms</span>`;
          histRows.appendChild(item);
        });
      }
    }

    // 6. Optional Hidden-by-Default Autonomous Task Dashboard
    if (global.AceTaskDashboard && typeof global.AceTaskDashboard.renderTaskDashboardCard === "function") {
      global.AceTaskDashboard.renderTaskDashboardCard(devBody, (goalsData && goalsData.goals) || []);
    }
  }

  async function refreshDashboard() {
    try {
      const [mRes, tRes, hRes, gRes] = await Promise.all([
        fetch("/api/metrics"),
        fetch("/api/tasks"),
        fetch("/api/execution/history?limit=100"),
        fetch("/api/autonomous/goals"),
      ]);
      const [metrics, tasksData, execData, goalsData] = await Promise.all([
        mRes.json(), tRes.json(), hRes.json(), gRes.json(),
      ]);
      renderDashboard(metrics, tasksData, execData, goalsData);
    } catch (e) {}
  }
  global.refreshDevDashboard = refreshDashboard;

  function openDevDrawer() {
    if (typeof global.closeAllDrawers === "function") global.closeAllDrawers();
    devDrawer.classList.add("open");
    document.getElementById("drawerBackdrop")?.classList.add("open");
    refreshDashboard();
    if (!pollTimer) {
      pollTimer = setInterval(() => {
        if (devDrawer.classList.contains("open")) refreshDashboard();
      }, 2500);
    }
  }

  function closeDevDrawer() {
    devDrawer?.classList.remove("open");
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  devBtn?.addEventListener("click", openDevDrawer);
  closeDevBtn?.addEventListener("click", closeDevDrawer);
  global.closeDevDrawer = closeDevDrawer;
})(window);
