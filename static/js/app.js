(function () {
  "use strict";

  const LIGHT_SPIRAL_COLORS = ["#f2f5ff", "#7fb2ff", "#2f6bff"];
  const DARK_SPIRAL_COLORS = ["#0f172a", "#2563eb", "#60a5fa"];

  const SLASH_COMMANDS = [
    { cmd: "/calc", desc: "Evaluate a math expression safely", template: "Calculate: " },
    { cmd: "/weather", desc: "Check live weather for a city", template: "What is the current weather in " },
    { cmd: "/docs", desc: "Search local PDF, DOCX & TXT documents", template: "Search my documents for " },
    { cmd: "/image", desc: "Analyze an image with Moondream", template: "Analyze the image in my documents folder: " },
    { cmd: "/python", desc: "Execute Python code locally", template: "Run Python code to " },
    { cmd: "/db", desc: "Query local SQLite database", template: "Query the local SQLite database: " },
    { cmd: "/web", desc: "Search the web for latest info", template: "Search the internet for " },
    { cmd: "/open", desc: "Open a local file in Windows", template: "Open the local file named " },
    { cmd: "/remember", desc: "Save a permanent fact to Ace's memory", template: "Remember this fact about me: " },
    { cmd: "/imagine", desc: "Generate an AI image from a prompt", template: "/imagine " },
    { cmd: "/video", desc: "Generate a short animated video clip", template: "/video " }
  ];

  const chatScroll = document.getElementById("chatScroll");
  const chatStream = document.getElementById("chatStream");
  const welcomeState = document.getElementById("welcomeState");
  const chatForm = document.getElementById("chatForm");
  const messageInput = document.getElementById("messageInput");
  const sendBtn = document.getElementById("sendBtn");
  const attachBtn = document.getElementById("attachBtn");
  const attachInput = document.getElementById("attachInput");
  const attachPreviewBar = document.getElementById("attachPreviewBar");
  const drawerUploadBtn = document.getElementById("drawerUploadBtn");
  const fileInput = document.getElementById("fileInput");
  const micBtn = document.getElementById("micBtn");
  const voiceWavePill = document.getElementById("voiceWavePill");
  const voiceWaveText = document.getElementById("voiceWaveText");
  const ttsToggle = document.getElementById("ttsToggle");
  const clearBtn = document.getElementById("clearBtn");
  const exportBtn = document.getElementById("exportBtn");
  const modelSelect = document.getElementById("modelSelect");
  const activeModelLabel = document.getElementById("activeModelLabel");
  const chatsBtn = document.getElementById("chatsBtn");
  const sessionsDrawer = document.getElementById("sessionsDrawer");
  const closeSessionsBtn = document.getElementById("closeSessionsBtn");
  const newChatBtn = document.getElementById("newChatBtn");
  const sessionsList = document.getElementById("sessionsList");
  const docsBtn = document.getElementById("docsBtn");
  const docsCount = document.getElementById("docsCount");
  const drawerCount = document.getElementById("drawerCount");
  const docsDrawer = document.getElementById("docsDrawer");
  const drawerBackdrop = document.getElementById("drawerBackdrop");
  const closeDocsBtn = document.getElementById("closeDocsBtn");
  const docsList = document.getElementById("docsList");
  const slashMenu = document.getElementById("slashMenu");
  const themeToggle = document.getElementById("themeToggle");
  const themeIconSun = document.getElementById("themeIconSun");
  const themeIconMoon = document.getElementById("themeIconMoon");
  const brandLogoBtn = document.getElementById("brandLogoBtn");
  const healthPopover = document.getElementById("healthPopover");
  const healthStatusBadge = document.getElementById("healthStatusBadge");
  const healthOllama = document.getElementById("healthOllama");
  const healthActiveModel = document.getElementById("healthActiveModel");
  const healthVisionModel = document.getElementById("healthVisionModel");
  const healthToolsCount = document.getElementById("healthToolsCount");
  const healthFactsCount = document.getElementById("healthFactsCount");
  const dropOverlay = document.getElementById("dropOverlay");
  const toastContainer = document.getElementById("toastContainer");

  let isBusy = false;
  let isListening = false;
  let ttsEnabled = false;
  let dragDepth = 0;
  let conversationLog = [];
  let filteredCommands = [];
  let slashSelectedIndex = 0;
  let voicePollTimer = null;
  let pendingAttachment = null;

  const initialDark = document.documentElement.getAttribute("data-theme") === "dark";
  const lineSpiral = typeof window.createLineSpiral === "function"
    ? window.createLineSpiral(document.getElementById("lineSpiralBg"), {
        colors: initialDark ? DARK_SPIRAL_COLORS : LIGHT_SPIRAL_COLORS,
        lines: 5, layers: 3, twist: 1, speed: 1, spin: 0.2, streaks: 0.6, glow: 0.6,
        mouseInteraction: true, clickBurst: true, lightMode: !initialDark, opacity: initialDark ? 0.85 : 0.55
      })
    : null;

  function applyTheme(theme) {
    const isDark = theme === "dark";
    if (isDark) {
      document.documentElement.setAttribute("data-theme", "dark");
      themeIconSun.style.display = "block";
      themeIconMoon.style.display = "none";
    } else {
      document.documentElement.removeAttribute("data-theme");
      themeIconSun.style.display = "none";
      themeIconMoon.style.display = "block";
    }
    if (lineSpiral) {
      lineSpiral.setOptions({
        colors: isDark ? DARK_SPIRAL_COLORS : LIGHT_SPIRAL_COLORS,
        lightMode: !isDark,
        opacity: isDark ? 0.85 : 0.55
      });
    }
  }
  applyTheme(initialDark ? "dark" : "light");

  themeToggle.addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem("ai-agent-theme", next); } catch (e) {}
  });

  try { ttsEnabled = localStorage.getItem("ai-agent-tts") === "true"; } catch (e) {}
  function updateTtsUI() {
    ttsToggle.classList.toggle("is-active", ttsEnabled);
    ttsToggle.setAttribute("aria-pressed", String(ttsEnabled));
    const lbl = ttsToggle.querySelector(".btn-label");
    if (lbl) lbl.textContent = ttsEnabled ? "Voice: On" : "Voice: Off";
  }
  updateTtsUI();

  ttsToggle.addEventListener("click", () => {
    ttsEnabled = !ttsEnabled;
    updateTtsUI();
    try { localStorage.setItem("ai-agent-tts", String(ttsEnabled)); } catch (e) {}
    showToast(ttsEnabled ? "Spoken replies enabled" : "Spoken replies muted", "success");
  });

  function setVoiceWave(mode) {
    if (mode === "listening" || mode === "speaking") {
      voiceWaveText.textContent = mode === "listening" ? "Listening..." : "Speaking...";
      voiceWavePill.classList.add("visible");
    } else {
      voiceWavePill.classList.remove("visible");
    }
  }

  function monitorSpeakingStatus() {
    if (voicePollTimer) clearInterval(voicePollTimer);
    setVoiceWave("speaking");
    let ticks = 0;
    voicePollTimer = setInterval(async () => {
      ticks++;
      try {
        const res = await fetch("/voice/status");
        const data = await res.json();
        if (data.state === "idle" && ticks > 1) {
          clearInterval(voicePollTimer); voicePollTimer = null;
          if (!isListening) setVoiceWave("idle");
        } else if (data.state === "speaking" || data.state === "listening") {
          setVoiceWave(data.state);
        }
      } catch (e) {
        clearInterval(voicePollTimer); voicePollTimer = null;
        if (!isListening) setVoiceWave("idle");
      }
      if (ticks > 120) { clearInterval(voicePollTimer); voicePollTimer = null; if (!isListening) setVoiceWave("idle"); }
    }, 450);
  }

  function showToast(message, type = "success") {
    const toast = document.createElement("div");
    toast.className = "toast " + type;
    toast.textContent = message;
    toastContainer.appendChild(toast);
    setTimeout(() => { toast.style.opacity = "0"; setTimeout(() => toast.remove(), 220); }, 3400);
  }

  function updateActiveModelSubtitle(modelId) {
    const display = (modelId === "ace:latest" || modelId === "ace") ? "Ace" : modelId;
    activeModelLabel.textContent = display + " • Local AI OS";
  }

  async function loadModels() {
    try {
      const res = await fetch("/models");
      const data = await res.json();
      const options = data.model_options || [{ id: "ace:latest", label: "Ace (Custom)" }];
      let saved = "";
      try { saved = localStorage.getItem("ai-agent-model") || ""; } catch (e) {}
      modelSelect.innerHTML = "";
      const ids = [];
      options.forEach((o) => {
        ids.push(o.id);
        const opt = document.createElement("option");
        opt.value = o.id;
        opt.textContent = o.label;
        modelSelect.appendChild(opt);
      });
      const chosen = ids.includes(saved) ? saved : (data.default || ids[0]);
      modelSelect.value = chosen;
      updateActiveModelSubtitle(chosen);
    } catch (e) { updateActiveModelSubtitle(modelSelect.value); }
  }

  modelSelect.addEventListener("change", () => {
    const chosen = modelSelect.value;
    updateActiveModelSubtitle(chosen);
    try { localStorage.setItem("ai-agent-model", chosen); } catch (e) {}
    showToast("Switched model to " + (modelSelect.options[modelSelect.selectedIndex]?.textContent || chosen), "success");
  });

  function closeAllDrawers() {
    docsDrawer.classList.remove("open");
    sessionsDrawer.classList.remove("open");
    if (typeof window.closeDevDrawer === "function") window.closeDevDrawer();
    drawerBackdrop.classList.remove("open");
  }
  window.closeAllDrawers = closeAllDrawers;

  docsBtn.addEventListener("click", () => { closeAllDrawers(); docsDrawer.classList.add("open"); drawerBackdrop.classList.add("open"); refreshDocuments(); });
  chatsBtn.addEventListener("click", () => { closeAllDrawers(); sessionsDrawer.classList.add("open"); drawerBackdrop.classList.add("open"); refreshSessions(); });
  closeDocsBtn.addEventListener("click", closeAllDrawers);
  closeSessionsBtn.addEventListener("click", closeAllDrawers);
  drawerBackdrop.addEventListener("click", closeAllDrawers);

  async function refreshSessions() {
    try {
      const res = await fetch("/sessions");
      const data = await res.json();
      sessionsList.innerHTML = "";
      const sessions = data.sessions || [];
      if (!sessions.length) { sessionsList.innerHTML = '<div class="drawer-empty">No saved sessions yet.</div>'; return; }
      sessions.forEach((sess) => {
        const card = document.createElement("div");
        card.className = "session-card" + (sess.id === data.active_session_id ? " active" : "");
        card.innerHTML =
          `<div class="session-top"><div class="session-title"></div><button type="button" class="doc-btn danger">Delete</button></div>` +
          `<div class="session-meta"><span>${Number(sess.message_count || 0)} messages</span><span>${sess.id === data.active_session_id ? "Active" : "Open"}</span></div>`;
        card.querySelector(".session-title").textContent = sess.title || "New Chat";
        card.querySelector(".danger").addEventListener("click", async (e) => {
          e.stopPropagation();
          const delRes = await fetch("/sessions/" + sess.id, { method: "DELETE" });
          const delData = await delRes.json();
          if (delRes.ok) { renderMessagesList(delData.messages || []); refreshSessions(); showToast("Session deleted"); }
        });
        card.addEventListener("click", async () => {
          const r = await fetch(`/sessions/${sess.id}/load`, { method: "POST" });
          const d = await r.json();
          if (r.ok) { renderMessagesList(d.messages || []); closeAllDrawers(); }
        });
        sessionsList.appendChild(card);
      });
    } catch (e) { sessionsList.innerHTML = '<div class="drawer-empty">Could not load sessions.</div>'; }
  }

  newChatBtn.addEventListener("click", async () => {
    const res = await fetch("/sessions/new", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: "New Chat" }) });
    if (res.ok) { renderMessagesList([]); closeAllDrawers(); showToast("Started new chat"); messageInput.focus(); }
  });

  async function refreshDocuments() {
    try {
      const res = await fetch("/documents");
      const data = await res.json();
      const files = data.files || [];
      docsCount.textContent = String(files.length);
      drawerCount.textContent = String(files.length);
      docsList.innerHTML = "";
      if (!files.length) { docsList.innerHTML = '<div class="drawer-empty">No files in <code>documents/</code> yet.</div>'; return; }
      files.forEach((file) => {
        const card = document.createElement("div");
        card.className = "doc-card";
        card.innerHTML =
          `<div class="doc-top"><div class="doc-name"></div><div class="doc-badges"><span class="doc-badge">${file.kind === "image" ? "IMG" : (file.ext || "").replace(".", "")}</span><span class="doc-size">${file.size_label || ""}</span></div></div>` +
          `<div class="doc-actions"><button type="button" class="doc-btn primary">${file.kind === "image" ? "Analyze Image" : "Summarize"}</button><button type="button" class="doc-btn danger">Delete</button></div>`;
        card.querySelector(".doc-name").textContent = file.name;
        card.querySelector(".primary").addEventListener("click", () => {
          closeAllDrawers();
          sendMessage(file.kind === "image" ? `Analyze the image '${file.name}' in documents.` : `Search and summarize '${file.name}' from documents.`);
        });
        card.querySelector(".danger").addEventListener("click", async () => {
          const r = await fetch("/documents/" + encodeURIComponent(file.name), { method: "DELETE" });
          if (r.ok) { showToast("Deleted " + file.name); refreshDocuments(); }
        });
        docsList.appendChild(card);
      });
    } catch (e) {}
  }

  function hideSlashMenu() { slashMenu.classList.remove("visible"); filteredCommands = []; }
  function renderSlashMenu(query) {
    const q = query.toLowerCase();
    filteredCommands = SLASH_COMMANDS.filter((c) => c.cmd.startsWith(q) || c.desc.toLowerCase().includes(q.slice(1)));
    if (!filteredCommands.length) { hideSlashMenu(); return; }
    slashSelectedIndex = Math.min(slashSelectedIndex, filteredCommands.length - 1);
    slashMenu.innerHTML = "";
    filteredCommands.forEach((item, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "slash-item" + (idx === slashSelectedIndex ? " selected" : "");
      btn.innerHTML = '<span class="slash-cmd"></span><span class="slash-desc"></span>';
      btn.querySelector(".slash-cmd").textContent = item.cmd;
      btn.querySelector(".slash-desc").textContent = item.desc;
      btn.addEventListener("mousedown", (e) => { e.preventDefault(); applySlashCommand(item); });
      slashMenu.appendChild(btn);
    });
    slashMenu.classList.add("visible");
  }
  function applySlashCommand(item) { messageInput.value = item.template; hideSlashMenu(); resizeTextarea(); messageInput.focus(); }
  function resizeTextarea() { messageInput.style.height = "auto"; messageInput.style.height = Math.min(messageInput.scrollHeight, 180) + "px"; }

  messageInput.addEventListener("input", () => {
    resizeTextarea();
    const val = messageInput.value;
    if (val.startsWith("/") && !val.includes("\n") && !val.includes(" ")) { slashSelectedIndex = 0; renderSlashMenu(val); }
    else hideSlashMenu();
  });

  messageInput.addEventListener("keydown", (e) => {
    if (slashMenu.classList.contains("visible") && filteredCommands.length) {
      if (e.key === "ArrowDown") { e.preventDefault(); slashSelectedIndex = (slashSelectedIndex + 1) % filteredCommands.length; renderSlashMenu(messageInput.value); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); slashSelectedIndex = (slashSelectedIndex - 1 + filteredCommands.length) % filteredCommands.length; renderSlashMenu(messageInput.value); return; }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); applySlashCommand(filteredCommands[slashSelectedIndex]); return; }
      if (e.key === "Escape") { e.preventDefault(); hideSlashMenu(); return; }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!isBusy && (messageInput.value.trim() || pendingAttachment)) sendMessage(messageInput.value.trim());
    }
  });

  function escapeHtml(str) {
    return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function formatInline(escaped) {
    const inlineCodes = [];
    let text = escaped.replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = inlineCodes.length;
      inlineCodes.push('<code class="inline-code">' + code + "</code>");
      return "@@INLINECODE_" + idx + "@@";
    });
    text = text.replace(/&lt;video\s+src=&quot;(\/static\/generated\/[^&quot;\s]+)&quot;[^&gt;]*&gt;&lt;\/video&gt;/gi, (_, url) =>
      `<div class="media-card"><video src="${url}" controls autoplay loop muted playsinline></video><div class="media-footer"><span>Generated Video</span><a class="media-download" href="${url}" download>Download</a></div></div>`
    );
    text = text.replace(/&lt;img\s+src=&quot;(\/static\/generated\/[^&quot;\s]+)&quot;[^&gt;]*\/?&gt;/gi, (_, url) =>
      `<div class="media-card"><img src="${url}" alt="Generated Animation" loading="lazy" /><div class="media-footer"><span>Generated Animation</span><a class="media-download" href="${url}" download>Download</a></div></div>`
    );
    text = text.replace(/!\[([^\]]*)\]\(((?:\/static\/generated\/|https?:\/\/)[^\s)]+)\)/gi, (_, label, url) =>
      `<div class="media-card"><img src="${url}" alt="${label || "Generated Image"}" loading="lazy" /><div class="media-footer"><span>${label || "Generated Image"}</span><a class="media-download" href="${url}" download>Download</a></div></div>`
    );
    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`);
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
    return text.replace(/@@INLINECODE_(\d+)@@/g, (_, idx) => inlineCodes[Number(idx)]);
  }

  function renderMarkdownBlocks(segment) {
    const lines = segment.split(/\r?\n/), html = [];
    let i = 0;
    while (i < lines.length) {
      const trimmed = lines[i].trim();
      if (!trimmed) { i++; continue; }
      if (/^(---|\*\*\*|___)$/.test(trimmed)) { html.push("<hr>"); i++; continue; }
      const h = trimmed.match(/^(#{1,4})\s+(.*)$/);
      if (h) { html.push(`<h${h[1].length}>${formatInline(escapeHtml(h[2]))}</h${h[1].length}>`); i++; continue; }
      if (trimmed.startsWith("> ")) {
        const q = [];
        while (i < lines.length && lines[i].trim().startsWith("> ")) { q.push(formatInline(escapeHtml(lines[i].trim().slice(2)))); i++; }
        html.push("<blockquote>" + q.join("<br>") + "</blockquote>"); continue;
      }
      if (/^[-*]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) { items.push("<li>" + formatInline(escapeHtml(lines[i].trim().replace(/^[-*]\s+/, ""))) + "</li>"); i++; }
        html.push("<ul>" + items.join("") + "</ul>"); continue;
      }
      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) { items.push("<li>" + formatInline(escapeHtml(lines[i].trim().replace(/^\d+\.\s+/, ""))) + "</li>"); i++; }
        html.push("<ol>" + items.join("") + "</ol>"); continue;
      }
      const para = [];
      while (i < lines.length && lines[i].trim() !== "" && !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+|>\s+|---|\*\*\*|___)/.test(lines[i].trim())) {
        para.push(formatInline(escapeHtml(lines[i]))); i++;
      }
      html.push("<p>" + para.join("<br>") + "</p>");
    }
    return html.join("");
  }

  function renderMarkdown(rawText) {
    const container = document.createElement("div");
    container.className = "md-body";
    const fence = /```([a-zA-Z0-9_+-]*)\r?\n([\s\S]*?)```/g;
    let last = 0, match;
    while ((match = fence.exec(rawText)) !== null) {
      if (match.index > last) {
        const frag = document.createElement("div");
        frag.innerHTML = renderMarkdownBlocks(rawText.slice(last, match.index));
        while (frag.firstChild) container.appendChild(frag.firstChild);
      }
      const codeContent = match[2].replace(/\n$/, "");
      const block = document.createElement("div");
      block.className = "code-block";
      block.innerHTML = `<div class="code-header"><span>${escapeHtml(match[1] || "code")}</span><button type="button" class="copy-btn">Copy</button></div><pre><code></code></pre>`;
      block.querySelector("code").textContent = codeContent;
      const copyBtn = block.querySelector(".copy-btn");
      copyBtn.addEventListener("click", async () => {
        await navigator.clipboard.writeText(codeContent);
        copyBtn.textContent = "Copied!"; copyBtn.classList.add("copied");
        setTimeout(() => { copyBtn.textContent = "Copy"; copyBtn.classList.remove("copied"); }, 1800);
      });
      container.appendChild(block);
      last = fence.lastIndex;
    }
    if (last < rawText.length) {
      const frag = document.createElement("div");
      frag.innerHTML = renderMarkdownBlocks(rawText.slice(last));
      while (frag.firstChild) container.appendChild(frag.firstChild);
    }
    return container;
  }

  function createAkAvatar() {
    const av = document.createElement("div");
    av.className = "ak-avatar";
    av.innerHTML = '<svg viewBox="0 0 64 64" aria-hidden="true"><use href="#ak-emblem"></use></svg>';
    return av;
  }

  function createToolPill(labelText) {
    const pill = document.createElement("span");
    pill.className = "tool-pill";
    pill.textContent = labelText;
    return pill;
  }

  function buildActionBar(row, rawText, promptText) {
    const actions = document.createElement("div");
    actions.className = "message-actions";
    actions.innerHTML =
      '<button type="button" class="msg-action-btn copy-msg">Copy</button>' +
      '<button type="button" class="msg-action-btn read-msg">Read Aloud</button>' +
      '<button type="button" class="msg-action-btn regen-msg">Regenerate</button>';
    actions.querySelector(".copy-msg").addEventListener("click", async (e) => {
      await navigator.clipboard.writeText(rawText);
      e.target.textContent = "Copied!"; setTimeout(() => { e.target.textContent = "Copy"; }, 1600);
    });
    actions.querySelector(".read-msg").addEventListener("click", async () => {
      const r = await fetch("/speak", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: rawText }) });
      if (r.ok) monitorSpeakingStatus();
    });
    actions.querySelector(".regen-msg").addEventListener("click", () => {
      if (isBusy) return;
      const rows = chatStream.querySelectorAll(".message-row.assistant:not(.error)");
      regenerateResponse(row, rows.length && rows[rows.length - 1] === row, promptText);
    });
    return actions;
  }

  function appendMessage(role, content, options = {}) {
    if (welcomeState) welcomeState.style.display = "none";
    const row = document.createElement("div");
    row.className = "message-row " + role + (options.isError ? " error" : "");
    if (role === "assistant" && options.toolsUsed?.length) {
      const pw = document.createElement("div"); pw.className = "tool-pills";
      options.toolsUsed.forEach((t) => pw.appendChild(createToolPill("Used tool: " + t)));
      row.appendChild(pw);
    }
    const bw = document.createElement("div"); bw.className = "bubble-wrap";
    const bubble = document.createElement("div"); bubble.className = "bubble";
    if (role === "user") {
      if (options.attachmentName) {
        const badge = document.createElement("div"); badge.className = "user-attach-badge"; badge.textContent = "📎 " + options.attachmentName;
        bubble.appendChild(badge);
      }
      const txt = document.createElement("div"); txt.textContent = content; bubble.appendChild(txt);
    } else if (options.isError) {
      bubble.textContent = content;
    } else {
      bubble.appendChild(renderMarkdown(content));
    }
    bw.appendChild(bubble);
    if (role === "assistant" && !options.isError) {
      bw.appendChild(buildActionBar(row, content, options.promptText || ""));
      if (options.executionDetails && window.AceTimeline) {
        const dd = window.AceTimeline.buildExecutionDetailsElement(options.executionDetails);
        if (dd) bw.appendChild(dd);
      }
      conversationLog.push({ role: "assistant", content, toolsUsed: options.toolsUsed || [] });
      const bodyRow = document.createElement("div"); bodyRow.className = "assistant-body-row";
      bodyRow.appendChild(createAkAvatar()); bodyRow.appendChild(bw); row.appendChild(bodyRow);
    } else {
      if (role === "user") conversationLog.push({ role: "user", content });
      row.appendChild(bw);
    }
    chatStream.appendChild(row);
    chatScroll.scrollTop = chatScroll.scrollHeight;
    return row;
  }

  function renderMessagesList(messages) {
    Array.from(chatStream.children).forEach((c) => { if (c !== welcomeState) c.remove(); });
    conversationLog = [];
    if (!messages?.length) { welcomeState.style.display = "flex"; return; }
    let lastUser = "";
    messages.forEach((m) => {
      if (m.role === "user") { lastUser = m.content; appendMessage("user", m.content); }
      else if (m.role === "assistant") {
        const tools = m.tools_used?.length ? m.tools_used : (m.tool_used ? [m.tool_used] : []);
        appendMessage("assistant", m.content, { toolsUsed: tools, promptText: lastUser });
      }
    });
  }

  function showTypingIndicator(statusText = "Ace is thinking...") {
    if (welcomeState) welcomeState.style.display = "none";
    const row = document.createElement("div"); row.className = "message-row assistant";
    const bodyRow = document.createElement("div"); bodyRow.className = "assistant-body-row";
    bodyRow.appendChild(createAkAvatar());
    const b = document.createElement("div"); b.className = "typing-bubble";
    b.innerHTML = '<span class="typing-dots"><span></span><span></span><span></span></span><span class="typing-label"></span>';
    b.querySelector(".typing-label").textContent = statusText;
    bodyRow.appendChild(b); row.appendChild(bodyRow); chatStream.appendChild(row);
    chatScroll.scrollTop = chatScroll.scrollHeight;
    return row;
  }

  function renderAttachPreview() {
    attachPreviewBar.innerHTML = "";
    if (!pendingAttachment) { attachPreviewBar.classList.remove("visible"); return; }
    const pill = document.createElement("span"); pill.className = "attach-pill";
    pill.innerHTML = `<span>📎 ${escapeHtml(pendingAttachment.displayName)}</span><button type="button" class="attach-remove">×</button>`;
    pill.querySelector(".attach-remove").addEventListener("click", () => { pendingAttachment = null; renderAttachPreview(); });
    attachPreviewBar.appendChild(pill); attachPreviewBar.classList.add("visible");
  }

  async function sendMessage(text, confirmToken = "") {
    const trimmed = (text || "").trim();
    const activeAttachment = pendingAttachment;
    if ((!trimmed && !activeAttachment && !confirmToken) || isBusy) return;
    const effectivePrompt = trimmed || "Analyze the attached file.";
    if (!confirmToken) {
      hideSlashMenu();
      appendMessage("user", effectivePrompt, { attachmentName: activeAttachment ? activeAttachment.displayName : "" });
      messageInput.value = ""; pendingAttachment = null; renderAttachPreview(); resizeTextarea();
    }
    isBusy = true; sendBtn.disabled = true; micBtn.disabled = true;
    const indicator = showTypingIndicator("Supervisor routing...");
    let streamRow = null, pillsWrap = null, bubble = null, bubbleWrap = null, accumulated = "";
    const toolsUsed = [];
    const tlCtrl = window.AceTimeline ? window.AceTimeline.createController() : null;

    function ensureStreamRow() {
      if (streamRow) return;
      indicator.remove();
      streamRow = document.createElement("div"); streamRow.className = "message-row assistant";
      pillsWrap = document.createElement("div"); pillsWrap.className = "tool-pills"; pillsWrap.style.display = "none";
      streamRow.appendChild(pillsWrap);
      bubbleWrap = document.createElement("div"); bubbleWrap.className = "bubble-wrap";
      bubble = document.createElement("div"); bubble.className = "bubble"; bubble.style.display = "none";
      bubbleWrap.appendChild(bubble);
      const bodyRow = document.createElement("div"); bodyRow.className = "assistant-body-row";
      bodyRow.appendChild(createAkAvatar()); bodyRow.appendChild(bubbleWrap);
      streamRow.appendChild(bodyRow); chatStream.appendChild(streamRow);
      if (tlCtrl) tlCtrl.mountInto(bubbleWrap, bubble);
    }

    try {
      const res = await fetch("/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: effectivePrompt,
          model: modelSelect.value,
          tts: ttsEnabled,
          attached_file: activeAttachment ? activeAttachment.storedName : "",
          confirm_token: confirmToken
        })
      });
      const reader = res.body.getReader(), decoder = new TextDecoder("utf-8");
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n"); buffer = lines.pop() || "";
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith("data:")) continue;
          let evt; try { evt = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
          if (evt.type === "timeline") {
            ensureStreamRow();
            if (tlCtrl) tlCtrl.handleTimelineEvent(evt);
            chatScroll.scrollTop = chatScroll.scrollHeight;
          } else if (evt.type === "agent") {
            if (indicator.parentNode) indicator.querySelector(".typing-label").textContent = `${evt.agent} (${evt.model})...`;
          } else if (evt.type === "tool") {
            toolsUsed.push(evt.name);
            if (indicator.parentNode) indicator.querySelector(".typing-label").textContent = "Running " + evt.name + "...";
          } else if (evt.type === "confirm_required") {
            if (streamRow) streamRow.remove();
            if (indicator.parentNode) indicator.remove();
            if (window.confirm(`${evt.reason}\n\nAllow Ace to run '${evt.tool}'?`)) {
              const cRes = await fetch("/api/security/confirm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: evt.confirmation_token }) });
              if (cRes.ok) { isBusy = false; await sendMessage(effectivePrompt, evt.confirmation_token); return; }
            }
            appendMessage("assistant", "Action cancelled by user security policy.", { isError: true }); return;
          } else if (evt.type === "token") {
            ensureStreamRow();
            bubble.style.display = "block";
            if (toolsUsed.length && !pillsWrap.children.length) {
              pillsWrap.style.display = "flex"; toolsUsed.forEach((t) => pillsWrap.appendChild(createToolPill("Used tool: " + t)));
            }
            accumulated += evt.content || "";
            bubble.innerHTML = ""; bubble.appendChild(renderMarkdown(accumulated));
            chatScroll.scrollTop = chatScroll.scrollHeight;
          } else if (evt.type === "error") {
            if (streamRow) streamRow.remove();
            if (indicator.parentNode) indicator.remove();
            appendMessage("assistant", evt.error || "Stream error", { isError: true }); return;
          } else if (evt.type === "done") {
            ensureStreamRow();
            bubble.style.display = "block";
            const finalReply = (evt.reply !== undefined ? evt.reply : accumulated) || "I couldn't retrieve that information because the tool is unavailable.";
            const finalTools = evt.tools_used?.length ? evt.tools_used : toolsUsed;
            if (finalTools.length && !pillsWrap.children.length) {
              pillsWrap.style.display = "flex"; finalTools.forEach((t) => pillsWrap.appendChild(createToolPill("Used tool: " + t)));
            }
            bubble.innerHTML = ""; bubble.appendChild(renderMarkdown(finalReply));
            bubbleWrap.appendChild(buildActionBar(streamRow, finalReply, effectivePrompt));
            if (tlCtrl) tlCtrl.finalize(evt.execution_details, bubbleWrap);
            conversationLog.push({ role: "assistant", content: finalReply, toolsUsed: finalTools });
            if (ttsEnabled && finalReply) monitorSpeakingStatus();
            if (finalTools.length) refreshDocuments();
            chatScroll.scrollTop = chatScroll.scrollHeight;
          }
        }
      }
    } catch (e) {
      if (streamRow) streamRow.remove();
      if (indicator.parentNode) indicator.remove();
      appendMessage("assistant", "Network error: Could not reach Flask server.", { isError: true });
    } finally {
      isBusy = false; sendBtn.disabled = false; micBtn.disabled = isListening; messageInput.focus();
    }
  }

  async function regenerateResponse(row, isLatest, promptText) {
    isBusy = true; sendBtn.disabled = true;
    if (isLatest) row.remove();
    const ind = showTypingIndicator("Ace is regenerating...");
    try {
      const r = await fetch("/regenerate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ model: modelSelect.value, tts: ttsEnabled, replace_last: isLatest, prompt: promptText || "" }) });
      const d = await r.json(); ind.remove();
      appendMessage("assistant", d.reply || d.error || "", { isError: !r.ok, toolsUsed: d.tools_used || [], promptText, executionDetails: d.execution_details || null });
    } catch (e) { ind.remove(); }
    finally { isBusy = false; sendBtn.disabled = false; }
  }

  chatForm.addEventListener("submit", (e) => { e.preventDefault(); sendMessage(messageInput.value); });
  document.querySelectorAll(".suggestion-chip").forEach((c) => c.addEventListener("click", () => sendMessage(c.getAttribute("data-prompt"))));

  attachBtn.addEventListener("click", () => attachInput.click());
  drawerUploadBtn.addEventListener("click", () => fileInput.click());
  attachInput.addEventListener("change", async () => {
    if (!attachInput.files.length) return;
    const f = attachInput.files[0]; attachInput.value = "";
    const fd = new FormData(); fd.append("file", f);
    const r = await fetch("/chat/attach", { method: "POST", body: fd });
    const d = await r.json();
    if (r.ok) { pendingAttachment = { displayName: d.display_name, storedName: d.attached_file }; renderAttachPreview(); showToast("Attached " + d.display_name); }
    else showToast(d.error || "Attach failed", "error");
  });

  async function uploadFiles(files) {
    const fd = new FormData(); for (const f of files) fd.append("file", f);
    const r = await fetch("/upload", { method: "POST", body: fd });
    const d = await r.json();
    if (r.ok) { showToast(d.message); refreshDocuments(); } else showToast(d.error || "Upload failed", "error");
  }
  fileInput.addEventListener("change", () => { if (fileInput.files.length) { uploadFiles(fileInput.files); fileInput.value = ""; } });
  window.addEventListener("dragenter", (e) => { if (e.dataTransfer?.types.includes("Files")) { dragDepth++; dropOverlay.classList.add("visible"); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) dropOverlay.classList.remove("visible"); });
  window.addEventListener("drop", (e) => { e.preventDefault(); dragDepth = 0; dropOverlay.classList.remove("visible"); if (e.dataTransfer?.files.length) uploadFiles(e.dataTransfer.files); });

  micBtn.addEventListener("click", async () => {
    if (isBusy || isListening) return;
    isListening = true; micBtn.classList.add("listening"); micBtn.disabled = true; setVoiceWave("listening");
    try {
      const r = await fetch("/listen", { method: "POST" });
      const d = await r.json(); setVoiceWave("idle");
      if (r.ok && d.text) { messageInput.value = d.text; resizeTextarea(); await sendMessage(d.text); }
      else showToast(d.error || "Did not catch speech", "error");
    } catch (e) { setVoiceWave("idle"); } finally { isListening = false; micBtn.classList.remove("listening"); micBtn.disabled = isBusy; }
  });

  clearBtn.addEventListener("click", async () => {
    if (isBusy) return;
    const r = await fetch("/clear", { method: "POST" });
    if (r.ok) { renderMessagesList([]); showToast("Conversation cleared"); }
  });

  exportBtn.addEventListener("click", () => {
    if (!conversationLog.length) return showToast("Nothing to export", "error");
    const lines = ["# Ace — Conversation Export", ""];
    conversationLog.forEach((e) => lines.push(e.role === "user" ? `## You\n\n${e.content}\n` : `## Ace\n\n${e.content}\n`));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" }));
    a.download = `ace-chat-${new Date().toISOString().slice(0, 10)}.md`;
    a.click();
  });

  brandLogoBtn.addEventListener("click", async (e) => {
    e.stopPropagation();
    const open = !healthPopover.classList.contains("open");
    healthPopover.classList.toggle("open", open);
    if (open) {
      const r = await fetch("/health"); const d = await r.json();
      healthStatusBadge.textContent = d.ollama_connected ? "Online" : "Offline";
      healthStatusBadge.classList.toggle("offline", !d.ollama_connected);
      healthOllama.textContent = d.ollama_connected ? "Connected" : "Unreachable";
      healthActiveModel.textContent = `${d.active_model} (${d.base_model || "qwen2.5:3b"})`;
      healthVisionModel.textContent = `${d.vision_model}${d.vision_ready ? " ✓" : ""}`;
      healthToolsCount.textContent = String(d.tools_loaded ?? 11);
      healthFactsCount.textContent = String(d.saved_facts_count ?? 0);
    }
  });
  document.addEventListener("click", (e) => { if (!healthPopover.contains(e.target) && e.target !== brandLogoBtn) healthPopover.classList.remove("open"); });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeAllDrawers(); healthPopover.classList.remove("open"); } });

  loadModels();
  refreshDocuments();
  fetch("/history").then((r) => r.json()).then((d) => renderMessagesList(d.messages || [])).catch(() => {});
})();
