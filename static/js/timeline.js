(function (global) {
  "use strict";

  const DEV_MODE_KEY = "ace-dev-mode";

  function isDevMode() {
    try {
      return localStorage.getItem(DEV_MODE_KEY) === "true";
    } catch (e) {
      return false;
    }
  }

  function setDevMode(enabled) {
    try {
      localStorage.setItem(DEV_MODE_KEY, enabled ? "true" : "false");
    } catch (e) {}
    document.querySelectorAll(".exec-dev-panel").forEach((el) => {
      el.style.display = enabled ? "flex" : "none";
    });
  }

  function formatMs(ms) {
    const val = Number(ms || 0);
    if (!Number.isFinite(val) || val <= 0) return "";
    if (val < 1000) return `${Math.round(val)} ms`;
    return `${(val / 1000).toFixed(2)} sec`;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function buildExecutionDetailsElement(details) {
    if (!details || typeof details !== "object") return null;
    const el = document.createElement("details");
    el.className = "exec-details";

    const totalText = formatMs(details.total_duration_ms) || "0 ms";
    const conf = details.confidence_score != null ? Number(details.confidence_score).toFixed(2) : "—";
    const toolsText = (details.tools_used || []).length ? details.tools_used.join(", ") : "none";
    const plannerObj = details.planner || {};
    const plannerText = plannerObj.skipped
      ? "Skipped (Fast-path)"
      : `Plan (${(plannerObj.steps || []).length} steps)`;

    const summary = document.createElement("summary");
    summary.innerHTML = `<span class="exec-details-summary-meta">${escapeHtml(details.selected_agent || "Ace")} &bull; ${escapeHtml(totalText)} &bull; conf ${escapeHtml(conf)}</span>`;
    el.appendChild(summary);

    const body = document.createElement("div");
    body.className = "exec-details-body";

    const kv = document.createElement("div");
    kv.className = "exec-kv-grid";
    const fields = [
      ["Intent", details.intent || "general_chat"],
      ["Planner", plannerText],
      ["Selected Agent", details.selected_agent || "ResearchAgent"],
      ["Tools Used", toolsText],
      ["Model Used", details.model_used || "ace:latest"],
      ["Retries", String(details.retries ?? 0)],
      ["Execution Time", totalText],
      ["Confidence Score", conf],
      ["Verification Result", details.verification_result || "Verified"],
    ];
    kv.innerHTML = fields
      .map(
        ([k, v]) =>
          `<div class="exec-kv"><div class="exec-kv-k">${escapeHtml(k)}</div><div class="exec-kv-v">${escapeHtml(v)}</div></div>`
      )
      .join("");
    body.appendChild(kv);

    const stepDurations = details.step_durations || {};
    const durKeys = Object.keys(stepDurations);
    if (durKeys.length) {
      const chips = document.createElement("div");
      chips.className = "exec-step-durations";
      chips.innerHTML = durKeys
        .map((k) => `<span class="exec-dur-chip">${escapeHtml(k)}: ${escapeHtml(formatMs(stepDurations[k]) || "0 ms")}</span>`)
        .join("");
      body.appendChild(chips);
    }

    // Developer Mode block (hidden in normal mode)
    const devPanel = document.createElement("div");
    devPanel.className = "exec-dev-panel";
    devPanel.style.display = isDevMode() ? "flex" : "none";
    const graphStr = (details.agent_graph || []).map((g) => `${g.from} -> ${g.to}${g.model ? ` (${g.model})` : ""}`).join(" | ") || "Direct";
    const treeLines = (details.execution_tree || details.steps || []).map(
      (s) => `${s.icon || "•"} ${s.label}${s.detail ? ` — ${s.detail}` : ""}${s.duration_ms ? ` [${formatMs(s.duration_ms)}]` : ""}`
    );
    const toolLatStr = Object.entries(details.tool_latencies || {})
      .map(([t, ms]) => `${t}: ${formatMs(ms) || "0 ms"}`)
      .join(", ") || "none";

    devPanel.innerHTML =
      `<div class="exec-dev-title">Developer Inspector (${escapeHtml(details.request_id || "")})</div>` +
      `<div class="exec-kv-grid">` +
      `  <div class="exec-kv"><div class="exec-kv-k">Request ID</div><div class="exec-kv-v">${escapeHtml(details.request_id || "")}</div></div>` +
      `  <div class="exec-kv"><div class="exec-kv-k">Tool Latency</div><div class="exec-kv-v">${escapeHtml(toolLatStr)}</div></div>` +
      `  <div class="exec-kv"><div class="exec-kv-k">Tokens (P / C / Total)</div><div class="exec-kv-v">${details.prompt_tokens || 0} / ${details.completion_tokens || 0} / ${details.token_count || 0}</div></div>` +
      `  <div class="exec-kv"><div class="exec-kv-k">Memory / Embed Hits</div><div class="exec-kv-v">${details.memory_retrieval_count || 0} / ${details.embedding_cache_hits || 0}</div></div>` +
      `  <div class="exec-kv"><div class="exec-kv-k">Model Selected</div><div class="exec-kv-v">${escapeHtml(details.model_used || "")}</div></div>` +
      `  <div class="exec-kv"><div class="exec-kv-k">Verifier Score</div><div class="exec-kv-v">${escapeHtml(conf)}</div></div>` +
      `</div>` +
      `<div style="font-size:11px;color:var(--text-muted);"><strong>Agent Graph:</strong> ${escapeHtml(graphStr)}</div>` +
      `<div style="font-size:11px;color:var(--text-muted);"><strong>Supervisor Decisions:</strong> ${escapeHtml((details.supervisor_decisions || []).join(" → ") || "Standard")}</div>` +
      `<pre class="exec-dev-tree">${escapeHtml(treeLines.join("\n"))}</pre>`;

    body.appendChild(devPanel);
    el.appendChild(body);
    return el;
  }

  function createController() {
    const root = document.createElement("div");
    root.className = "ace-timeline-live";
    root.style.display = "none";

    const header = document.createElement("div");
    header.className = "ace-tl-header";
    header.innerHTML = '<span>⚡ Execution Timeline</span><span class="ace-tl-total">Running...</span>';
    const stepsWrap = document.createElement("div");
    stepsWrap.className = "ace-tl-steps";

    root.appendChild(header);
    root.appendChild(stepsWrap);

    const stepNodes = new Map();
    let mounted = false;

    function mountInto(bubbleWrap, beforeNode) {
      if (!bubbleWrap || mounted) return;
      mounted = true;
      root.style.display = "block";
      if (beforeNode && beforeNode.parentNode === bubbleWrap) {
        bubbleWrap.insertBefore(root, beforeNode);
      } else {
        bubbleWrap.prepend(root);
      }
    }

    function upsertStep(step) {
      if (!step || !step.step_id) return;
      root.style.display = "block";
      let node = stepNodes.get(step.step_id);
      if (!node) {
        node = document.createElement("div");
        node.className = "ace-tl-step";
        stepsWrap.appendChild(node);
        stepNodes.set(step.step_id, node);
      }
      node.className = `ace-tl-step status-${step.status || "working"}`;
      const iconCls = `ace-tl-icon is-${step.status || "working"}`;
      const durText = formatMs(step.duration_ms);
      const progHtml =
        step.progress_percent !== null && step.progress_percent !== undefined
          ? `<div class="ace-tl-progress"><div class="ace-tl-progress-fill" style="width:${Number(step.progress_percent)}%"></div></div>`
          : "";

      node.innerHTML =
        `<div class="ace-tl-step-row">` +
        `  <div class="ace-tl-left">` +
        `    <span class="${iconCls}">${escapeHtml(step.icon || "⏳")}</span>` +
        `    <span class="ace-tl-label">${escapeHtml(step.label || "")}` +
        (step.detail ? `<span class="ace-tl-detail">— ${escapeHtml(step.detail)}</span>` : "") +
        `    </span>` +
        `  </div>` +
        `  <span class="ace-tl-dur">${escapeHtml(durText)}</span>` +
        `</div>` +
        progHtml;
    }

    function handleTimelineEvent(evt) {
      const data = evt.data || {};
      if (data.step) {
        upsertStep(data.step);
      }
      if (evt.event === "RESPONSE_COMPLETE" && data.step) {
        const totalEl = header.querySelector(".ace-tl-total");
        if (totalEl) totalEl.textContent = `⚡ ${data.step.detail || "Complete"}`;
      }
    }

    function finalize(details, bubbleWrap) {
      if (details && details.total_duration_ms) {
        const totalEl = header.querySelector(".ace-tl-total");
        if (totalEl) totalEl.textContent = `⚡ ${formatMs(details.total_duration_ms)}`;
      }
      if (bubbleWrap && details) {
        const dd = buildExecutionDetailsElement(details);
        if (dd) bubbleWrap.appendChild(dd);
      }
      // Collapse live step list gently after completion so chat stays clean while keeping summary/details
      if (root.parentNode && stepNodes.size > 0) {
        root.style.display = "none";
      }
    }

    return {
      root,
      mountInto,
      handleTimelineEvent,
      finalize,
    };
  }

  global.AceTimeline = {
    isDevMode,
    setDevMode,
    formatMs,
    createController,
    buildExecutionDetailsElement,
  };
})(window);
