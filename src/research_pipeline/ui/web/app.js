const state = {
  chats: [],
  papers: [],
  activeChatId: localStorage.getItem("activeChatId") ? Number(localStorage.getItem("activeChatId")) : null,
  fullDocument: localStorage.getItem("fullDocument") === "true",
  sending: false,
  authStatus: { configured: false, required_domain: "xyzuniversity.edu.in" },
  session: loadStoredSession(),
  loginMethod: "password",
  pendingRegEmail: null,
  editedFields: new Set(),
};

function loadStoredSession() {
  try {
    const raw = localStorage.getItem("authSession");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveStoredSession(session) {
  state.session = session;
  if (session) localStorage.setItem("authSession", JSON.stringify(session));
  else localStorage.removeItem("authSession");
}

const el = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatInline(raw) {
  let html = escapeHtml(raw);
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  html = html.replace(
    /\[(S\d+)\]/g,
    '<button type="button" class="cite-pill" data-cite="$1">[$1]</button>'
  );
  return html;
}

function isTableSeparator(line) {
  return /^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{0,}:?\s*\|?\s*$/.test(line);
}

function splitTableRow(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function renderMarkdown(text) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    // Fenced code block
    if (trimmed.startsWith("```")) {
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(escapeHtml(lines[i]));
        i += 1;
      }
      out.push(`<pre><code>${codeLines.join("\n")}</code></pre>`);
      i += 1;
      continue;
    }

    // Markdown table
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(lines[i]);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim().includes("|") && lines[i].trim() !== "") {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      const headHtml = headers.map((h) => `<th>${formatInline(h)}</th>`).join("");
      const bodyHtml = rows
        .map((r) => `<tr>${headers.map((_, idx) => `<td>${formatInline(r[idx] || "")}</td>`).join("")}</tr>`)
        .join("");
      out.push(`<div class="table-wrap"><table class="md-table"><thead><tr>${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>`);
      continue;
    }

    // Headings
    const hMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      const level = Math.min(4, Math.max(2, hMatch[1].length));
      out.push(`<h${level}>${formatInline(hMatch[2])}</h${level}>`);
      i += 1;
      continue;
    }

    // Blockquote
    if (/^>\s?/.test(trimmed)) {
      const quoteLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        quoteLines.push(formatInline(lines[i].trim().replace(/^>\s?/, "")));
        i += 1;
      }
      out.push(`<blockquote>${quoteLines.join("<br />")}</blockquote>`);
      continue;
    }

    // Unordered list
    if (/^[-*•]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^[-*•]\s+/, ""))}</li>`);
        i += 1;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
        i += 1;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // Blank line
    if (!trimmed) {
      i += 1;
      continue;
    }

    // Paragraph (coalesce plain lines)
    const para = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4}\s+|```|[-*•]\s+|\d+\.\s+|>\s?)/.test(lines[i].trim()) &&
      !(lines[i].includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      para.push(formatInline(lines[i].trim()));
      i += 1;
    }
    out.push(`<p>${para.join(" ")}</p>`);
  }

  return out.join("");
}

async function apiJson(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.session?.access_token && !headers.Authorization) {
    headers.Authorization = `Bearer ${state.session.access_token}`;
  }
  const resp = await fetch(`/api${path}`, { ...options, headers });
  if (resp.status === 401 && !path.startsWith("/auth/")) {
    showAuthScreen("Your session expired. Please sign in again.", true);
  }
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!resp.ok) {
    throw new Error((data && data.detail) || `HTTP ${resp.status}`);
  }
  return data;
}

function showToast(msg, durationMs = 4500) {
  const toast = el("composerToast");
  toast.textContent = msg;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), durationMs);
}

function syncFullDocUI() {
  const btn = el("fullDocToggleBtn");
  const chk = el("fullDocCheck");
  const range = el("topKRange");
  btn.classList.toggle("active", state.fullDocument);
  btn.setAttribute("aria-pressed", state.fullDocument ? "true" : "false");
  btn.textContent = state.fullDocument ? "📖 Whole paper: ON" : "📖 Read whole paper";
  chk.checked = state.fullDocument;
  range.disabled = state.fullDocument;
  updateWelcomeSubtitle();
}

async function refreshStatusAndPapers() {
  const [health, papers] = await Promise.all([
    apiJson("/health").catch(() => null),
    apiJson("/papers?limit=1000").catch(() => []),
  ]);

  state.papers = papers || [];
  state.totalPapers = health?.papers ?? state.papers.length;
  el("paperBadge").textContent = String(state.totalPapers);

  const select = el("paperSelect");
  const currentVal = select.value;
  select.innerHTML = '<option value="">All papers</option>';
  for (const p of state.papers) {
    const opt = document.createElement("option");
    opt.value = String(p.id);
    opt.textContent = p.title;
    select.appendChild(opt);
  }
  if (currentVal && [...select.options].some((o) => o.value === currentVal)) {
    select.value = currentVal;
  }

  renderModalPapers();
  updateWelcomeSubtitle();

  if (!health) {
    el("statusDot").className = "dot offline";
    el("statusText").textContent = "API offline";
    return;
  }
  const llm = health.llm || health.gemini || {};
  if (llm.reachable) {
    el("statusDot").className = "dot online";
    el("statusText").textContent = `${health.papers} papers · ${llm.active_model || "Gemini ready"}`;
  } else {
    el("statusDot").className = "dot warn";
    el("statusText").textContent = `${health.papers} papers · Gemini unavailable`;
  }
}

function updateWelcomeSubtitle() {
  const sel = el("paperSelect");
  const selectedText = sel.value ? sel.options[sel.selectedIndex]?.textContent : null;
  const modeHint = state.fullDocument
    ? "Whole-paper mode ON (reads every page)"
    : "Quick search mode";

  const totalCount = state.totalPapers ?? state.papers.length;
  if (selectedText) {
    el("welcomeSubtitle").textContent = `Focused on ${selectedText} · ${modeHint}`;
  } else if (totalCount === 0) {
    el("welcomeSubtitle").textContent = "No papers stored yet — click 📎 below or Add papers to upload a PDF.";
  } else {
    el("welcomeSubtitle").textContent = `Searching across ${totalCount} locally stored paper(s) · ${modeHint}`;
  }
}

function renderChatList() {
  const container = el("chatList");
  container.innerHTML = "";
  for (const chat of state.chats) {
    const item = document.createElement("div");
    item.className = `chat-item${chat.id === state.activeChatId ? " active" : ""}`;

    const titleSpan = document.createElement("span");
    titleSpan.className = "chat-title";
    titleSpan.textContent = chat.title || "New chat";
    titleSpan.title = chat.title || "New chat";
    item.appendChild(titleSpan);

    const delBtn = document.createElement("button");
    delBtn.className = "chat-del-btn";
    delBtn.type = "button";
    delBtn.title = "Delete chat";
    delBtn.textContent = "🗑";
    delBtn.addEventListener("click", async (evt) => {
      evt.stopPropagation();
      await deleteChat(chat.id);
    });
    item.appendChild(delBtn);

    item.addEventListener("click", () => selectChat(chat.id));
    container.appendChild(item);
  }
}

function appendMessageElement(msg) {
  const container = el("messagesContainer");
  if (msg.role === "user") {
    const div = document.createElement("div");
    div.className = "msg-user";
    div.textContent = msg.content;
    container.appendChild(div);
    return div;
  }

  const wrap = document.createElement("div");
  wrap.className = "msg-assistant";

  const avatar = document.createElement("div");
  avatar.className = "assistant-avatar";
  avatar.textContent = "✦";
  wrap.appendChild(avatar);

  const body = document.createElement("div");
  body.className = "assistant-body";

  const textDiv = document.createElement("div");
  textDiv.className = "assistant-text";
  textDiv.innerHTML = renderMarkdown(msg.content);
  body.appendChild(textDiv);

  const sources = msg.sources || [];
  if (sources.length > 0) {
    const cited = sources.filter((s) => s.cited);

    const details = document.createElement("details");
    details.className = "evidence-details";
    const summary = document.createElement("summary");
    const labelParts = [
      cited.length ? `Sources (${cited.length} cited)` : `Sources (${sources.length})`,
      msg.model ? msg.model : "",
    ].filter(Boolean);
    summary.textContent = labelParts.join(" · ");
    details.appendChild(summary);

    // Show cited passages first while keeping exact [S#] labels intact.
    const orderedSources = [...sources].sort((a, b) => Number(Boolean(b.cited)) - Number(Boolean(a.cited)));
    const itemByCite = new Map();

    for (const src of orderedSources) {
      const item = document.createElement("div");
      item.className = "evidence-item";
      const pages = src.page_start === src.page_end ? `p. ${src.page_start}` : `pp. ${src.page_start}-${src.page_end}`;
      const badge = src.cited ? "✓ Cited" : "Read";
      const head = document.createElement("div");
      head.className = "evidence-head";
      head.textContent = `[${src.citation_id}] ${badge} · ${src.title} — ${src.section_title || "Body"}, ${pages}`;
      item.appendChild(head);

      const p = document.createElement("div");
      p.className = "evidence-text";
      p.textContent = src.passage;
      item.appendChild(p);
      details.appendChild(item);
      itemByCite.set(src.citation_id, item);
    }

    textDiv.querySelectorAll(".cite-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        const target = itemByCite.get(pill.dataset.cite);
        if (!target) return;
        details.open = true;
        details.querySelectorAll(".evidence-item.highlight").forEach((n) => n.classList.remove("highlight"));
        target.classList.add("highlight");
        target.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    });

    body.appendChild(details);
  }

  wrap.appendChild(body);
  container.appendChild(wrap);
  return wrap;
}

function showWelcomeOrMessages(messages) {
  const welcome = el("welcomeView");
  const container = el("messagesContainer");
  container.innerHTML = "";

  if (!messages || messages.length === 0) {
    welcome.classList.remove("hidden");
    container.classList.add("hidden");
  } else {
    welcome.classList.add("hidden");
    container.classList.remove("hidden");
    for (const m of messages) appendMessageElement(m);
    el("chatScroll").scrollTop = el("chatScroll").scrollHeight;
  }
}

async function loadChats() {
  state.chats = (await apiJson("/chats?limit=50").catch(() => [])) || [];
  if (state.chats.length === 0) {
    const created = await apiJson("/chats", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "New chat" }),
    });
    state.chats = [created];
    state.activeChatId = created.id;
  } else if (!state.chats.some((c) => c.id === state.activeChatId)) {
    state.activeChatId = state.chats[0].id;
  }
  localStorage.setItem("activeChatId", String(state.activeChatId));
  renderChatList();
  await selectChat(state.activeChatId);
}

async function selectChat(chatId) {
  state.activeChatId = chatId;
  localStorage.setItem("activeChatId", String(chatId));
  renderChatList();

  const detail = await apiJson(`/chats/${chatId}`).catch(() => null);
  if (detail && detail.paper_id && [...el("paperSelect").options].some((o) => Number(o.value) === detail.paper_id)) {
    el("paperSelect").value = String(detail.paper_id);
  } else if (detail && !detail.paper_id) {
    el("paperSelect").value = "";
  }
  updateWelcomeSubtitle();
  showWelcomeOrMessages(detail ? detail.messages : []);
}

async function createOrFocusNewChat() {
  const existingEmpty = state.chats.find(
    (c) => Number(c.message_count) === 0 && String(c.title).toLowerCase() === "new chat"
  );
  if (existingEmpty) {
    await selectChat(existingEmpty.id);
    return;
  }
  const created = await apiJson("/chats", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "New chat" }),
  });
  state.chats.unshift(created);
  await selectChat(created.id);
}

async function deleteChat(chatId) {
  await apiJson(`/chats/${chatId}`, { method: "DELETE" });
  state.chats = state.chats.filter((c) => c.id !== chatId);
  if (state.activeChatId === chatId) {
    state.activeChatId = state.chats[0]?.id ?? null;
  }
  await loadChats();
}

async function sendQuestion(rawQuestion) {
  const question = rawQuestion.trim();
  if (!question || state.sending || !state.activeChatId) return;

  state.sending = true;
  el("sendBtn").disabled = true;
  el("welcomeView").classList.add("hidden");
  el("messagesContainer").classList.remove("hidden");

  appendMessageElement({ role: "user", content: question });
  const statusHint = el("retrieveOnlyCheck").checked
    ? "Searching passages..."
    : state.fullDocument
      ? "Reading the entire document page-by-page and synthesizing a clear answer..."
      : "Searching papers and writing a clear answer...";

  const thinking = appendMessageElement({ role: "assistant", content: statusHint });
  thinking.querySelector(".assistant-text").classList.add("typing-dots");
  el("chatScroll").scrollTop = el("chatScroll").scrollHeight;

  const paperVal = el("paperSelect").value;
  const sourceVal = el("sourceSelect").value;
  const payload = {
    question,
    top_k: Number(el("topKRange").value),
    retrieve_only: el("retrieveOnlyCheck").checked,
    full_document: state.fullDocument,
  };
  if (paperVal) payload.paper_id = Number(paperVal);
  else if (sourceVal) payload.source = sourceVal;

  try {
    await apiJson(`/chats/${state.activeChatId}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.chats = (await apiJson("/chats?limit=50")) || state.chats;
    renderChatList();
    await selectChat(state.activeChatId);
  } catch (err) {
    thinking.querySelector(".assistant-text").classList.remove("typing-dots");
    thinking.querySelector(".assistant-text").textContent = `Error: ${err.message}`;
  } finally {
    state.sending = false;
    el("sendBtn").disabled = false;
  }
}

function renderModalPapers() {
  const list = el("modalPaperList");
  const filter = (el("modalPaperSearch")?.value || "").trim().toLowerCase();
  list.innerHTML = "";
  if (state.papers.length === 0) {
    list.innerHTML = '<div class="tab-help">No papers stored yet.</div>';
    return;
  }
  const matches = filter
    ? state.papers.filter(
        (p) =>
          (p.title || "").toLowerCase().includes(filter) ||
          (p.source || "").toLowerCase().includes(filter) ||
          String(p.id) === filter
      )
    : state.papers;

  const limit = 100;
  const shown = matches.slice(0, limit);
  if (matches.length > limit) {
    const note = document.createElement("div");
    note.className = "tab-help";
    note.textContent = `Showing ${shown.length} of ${matches.length} matching papers — use the filter box above to narrow down.`;
    list.appendChild(note);
  }
  if (shown.length === 0) {
    list.innerHTML = '<div class="tab-help">No stored papers match that filter.</div>';
    return;
  }

  for (const p of shown) {
    const row = document.createElement("div");
    row.className = "modal-paper-row";
    const info = document.createElement("span");
    info.textContent = `#${p.id} [${p.source}] ${p.title} (${p.page_count}p · ${p.passage_count} passages)`;
    row.appendChild(info);

    const del = document.createElement("button");
    del.className = "chat-del-btn";
    del.type = "button";
    del.textContent = "🗑";
    del.title = "Delete paper";
    del.addEventListener("click", async () => {
      await apiJson(`/papers/${p.id}`, { method: "DELETE" });
      await refreshStatusAndPapers();
      setModalStatus(`Removed paper #${p.id}.`);
    });
    row.appendChild(del);
    list.appendChild(row);
  }
}

function setModalStatus(msg) {
  const box = el("modalStatus");
  box.textContent = msg;
  box.classList.remove("hidden");
}

async function uploadPdfFile(file, fromModal = false) {
  const form = new FormData();
  form.append("file", file);
  form.append("source", "university_library");
  if (fromModal) setModalStatus(`Indexing ${file.name}...`);
  else showToast(`Uploading & indexing ${file.name}...`, 12000);

  const res = await apiJson("/documents/upload-pdf", { method: "POST", body: form });
  await refreshStatusAndPapers();
  el("paperSelect").value = String(res.paper_id);
  updateWelcomeSubtitle();

  const msg = res.skipped
    ? `Already stored as #${res.paper_id}: ${res.title} (${res.passage_count} passages)`
    : `Ready! Indexed #${res.paper_id}: ${res.title} (${res.passage_count} passages)`;
  if (fromModal) setModalStatus(msg);
  else showToast(msg, 6000);
}

function setFullDocument(enabled) {
  state.fullDocument = Boolean(enabled);
  localStorage.setItem("fullDocument", state.fullDocument ? "true" : "false");
  syncFullDocUI();
}

function bindEvents() {
  el("toggleSidebarBtn").addEventListener("click", () => el("sidebar").classList.toggle("collapsed"));
  el("newChatBtn").addEventListener("click", createOrFocusNewChat);

  el("fullDocToggleBtn").addEventListener("click", () => setFullDocument(!state.fullDocument));
  el("fullDocCheck").addEventListener("change", (e) => setFullDocument(e.target.checked));

  el("optionsToggleBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    el("optionsMenu").classList.toggle("hidden");
  });
  document.addEventListener("click", (e) => {
    if (!el("optionsMenu").contains(e.target) && e.target !== el("optionsToggleBtn")) {
      el("optionsMenu").classList.add("hidden");
    }
  });
  el("topKRange").addEventListener("input", () => {
    el("topKVal").textContent = el("topKRange").value;
  });
  el("paperSelect").addEventListener("change", () => {
    el("sourceSelect").disabled = Boolean(el("paperSelect").value);
    updateWelcomeSubtitle();
  });

  document.querySelectorAll(".starter-card").forEach((btn) => {
    btn.addEventListener("click", () => sendQuestion(btn.dataset.q));
  });

  const input = el("questionInput");
  input.addEventListener("input", () => {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 150)}px`;
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      el("composerForm").requestSubmit();
    }
  });
  el("composerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = input.value;
    if (!val.trim() || state.sending) return;
    input.value = "";
    input.style.height = "auto";
    await sendQuestion(val);
  });

  el("attachPdfBtn").addEventListener("click", () => el("quickPdfInput").click());
  el("quickPdfInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      await uploadPdfFile(file, false);
    } catch (err) {
      showToast(`Upload failed: ${err.message}`, 6000);
    }
  });

  const openModal = () => el("libraryModal").classList.remove("hidden");
  const closeModal = () => el("libraryModal").classList.add("hidden");
  el("openLibraryBtn").addEventListener("click", openModal);
  el("closeModalBtn").addEventListener("click", closeModal);
  el("modalPaperSearch")?.addEventListener("input", renderModalPapers);
  el("libraryModal").addEventListener("click", (e) => {
    if (e.target === el("libraryModal")) closeModal();
  });

  document.querySelectorAll(".tab-btn").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      el(tab.dataset.tab).classList.add("active");
    });
  });

  el("uploadPdfSubmit").addEventListener("click", async () => {
    const file = el("modalPdfFile").files?.[0];
    if (!file) return setModalStatus("Choose a PDF file first.");
    try {
      await uploadPdfFile(file, true);
    } catch (err) {
      setModalStatus(`Upload failed: ${err.message}`);
    }
  });

  el("arxivSubmit").addEventListener("click", async () => {
    const val = el("arxivInput").value.trim();
    if (!val) return;
    const isId = /\d/.test(val) && (val.includes(".") || val.toLowerCase().includes("arxiv.org"));
    const body = isId
      ? { arxiv_ids: [val] }
      : { query: val, max_results: Number(el("arxivCount").value) || 2 };
    setModalStatus("Downloading & indexing from arXiv...");
    try {
      const items = await apiJson("/ingest/arxiv", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      await refreshStatusAndPapers();
      setModalStatus(`Processed ${items.length} arXiv paper(s).`);
    } catch (err) {
      setModalStatus(`arXiv failed: ${err.message}`);
    }
  });

  el("oaSubmit").addEventListener("click", async () => {
    const val = el("oaInput").value.trim();
    if (!val) return;
    const body = /^W\d+$/i.test(val)
      ? { work_ids: [val] }
      : { query: val, max_results: Number(el("oaCount").value) || 2 };
    setModalStatus("Downloading & indexing from OpenAlex...");
    try {
      const items = await apiJson("/ingest/openalex", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      await refreshStatusAndPapers();
      setModalStatus(`Processed ${items.length} OpenAlex paper(s).`);
    } catch (err) {
      setModalStatus(`OpenAlex failed: ${err.message}`);
    }
  });
}

function setAuthMessage(msg = "", isError = false) {
  const box = el("authMessage");
  if (!msg) {
    box.textContent = "";
    box.className = "auth-msg hidden";
    return;
  }
  box.textContent = msg;
  box.className = `auth-msg ${isError ? "error" : "success"}`;
}

function showAuthModal(defaultTab = "signin", message = "", isError = false) {
  el("authModal").classList.remove("hidden");
  if (defaultTab === "register") {
    el("authTabRegister").click();
  } else {
    el("authTabSignIn").click();
  }
  if (message) setAuthMessage(message, isError);
}

function hideAuthModal() {
  el("authModal").classList.add("hidden");
  setAuthMessage("");
}

function updateLandingNavAuth() {
  const p = state.session?.profile;
  if (p) {
    el("navLoginBtn").classList.add("hidden");
    el("navAuthStatusBtn").classList.remove("hidden");
    el("navAuthStatusBtn").textContent = `${p.full_name || p.email} · Profile`;
    el("navTryChatBtn").textContent = "Open Research Chat ↗";
    el("heroTryChatBtn").textContent = "Open Research Chat ↗";
  } else {
    el("navLoginBtn").classList.remove("hidden");
    el("navAuthStatusBtn").classList.add("hidden");
    el("navTryChatBtn").textContent = "Try Research Chat ↗";
    el("heroTryChatBtn").textContent = "Try Research Chat ↗";
  }
}

function showLandingPage() {
  el("appShell").classList.add("hidden");
  el("landingScreen").classList.remove("hidden");
  updateLandingNavAuth();
}

function showAuthScreen(message = "", isError = false) {
  saveStoredSession(null);
  state.activeChatId = null;
  state.chats = [];
  state.editedFields.clear();
  localStorage.removeItem("activeChatId");
  el("messagesContainer").innerHTML = "";
  el("chatList").innerHTML = "";
  el("appShell").classList.add("hidden");
  el("landingScreen").classList.remove("hidden");
  el("userCard").classList.add("hidden");
  updateLandingNavAuth();
  showAuthModal("signin", message, isError);
}

function renderUserCard(profile) {
  if (!profile) {
    el("userCard").classList.add("hidden");
    return;
  }
  const parts = String(profile.full_name || "C U").trim().split(/\s+/);
  const initials = parts.length >= 2
    ? (parts[0][0] + parts[parts.length - 1][0]).toUpperCase()
    : (parts[0].slice(0, 2) || "CU").toUpperCase();
  el("userAvatar").textContent = initials;
  el("userDisplayName").textContent = profile.full_name || profile.email;
  const roleLabel = profile.role ? profile.role.charAt(0).toUpperCase() + profile.role.slice(1) : "Member";
  el("userDisplayMeta").textContent = `${profile.department || "CSE"} · ${roleLabel}`;
  el("userCard").classList.remove("hidden");
}

async function enterChatWorkspace(profile) {
  renderUserCard(profile);
  updateLandingNavAuth();
  hideAuthModal();
  el("landingScreen").classList.add("hidden");
  el("appShell").classList.remove("hidden");
  syncFullDocUI();
  await refreshStatusAndPapers();
  await loadChats();
}

async function loadLandingStats() {
  const [health, stats] = await Promise.all([
    apiJson("/health").catch(() => null),
    apiJson("/commons/stats").catch(() => null),
  ]);
  const fmt = (n) => (typeof n === "number" ? n.toLocaleString() : null);
  if (stats) {
    if (fmt(stats.papers)) el("statPapers").textContent = fmt(stats.papers);
    if (fmt(stats.passages)) el("statPassages").textContent = fmt(stats.passages);
    if (fmt(stats.paper_citations)) el("statCitations").textContent = fmt(stats.paper_citations);
    if (fmt(stats.internal_paper_citations)) el("statInternalCitations").textContent = fmt(stats.internal_paper_citations);
    if (fmt(stats.rss_articles)) el("statRss").textContent = fmt(stats.rss_articles);
    if (fmt(stats.university_members)) el("statMembers").textContent = fmt(stats.university_members);
    const totalPosts = (stats.university_posts || 0) + (stats.university_comments || 0);
    if (totalPosts > 0) el("statPosts").textContent = totalPosts.toLocaleString();
    if (fmt(stats.activity_events)) el("statEvents").textContent = fmt(stats.activity_events);
  }
  if (health?.llm?.active_model) {
    el("statModel").textContent = health.llm.active_model;
  }
  if (stats?.papers && stats?.passages) {
    el("heroCalloutText").innerHTML =
      `Research Commons for XYZ University now indexes <strong>${stats.papers.toLocaleString()} library papers</strong> across 8 academic departments with ` +
      `<strong>${stats.passages.toLocaleString()}</strong> 384-d embeddings, live <strong>${escapeHtml(health?.llm?.active_model || "Gemini 3 Flash")}</strong> synthesis, and local PostgreSQL institutional auth.`;
  }
}

function requireInstitutionalEmail(email) {
  const clean = String(email || "").trim().toLowerCase();
  const domain = state.authStatus?.required_domain || "xyzuniversity.edu.in";
  if (!clean.endsWith(`@${domain}`) || clean.indexOf("@") <= 0) {
    throw new Error(`Please use your official @${domain} email address.`);
  }
  return clean;
}

let _parseTimer = null;
function scheduleEmailParsePreview(rawEmail) {
  const domain = state.authStatus?.required_domain || "xyzuniversity.edu.in";
  const badge = el("regDomainBadge");
  const lower = String(rawEmail || "").trim().toLowerCase();
  if (!lower) {
    badge.textContent = `@${domain} required`;
    badge.className = "domain-badge";
    return;
  }
  if (lower.endsWith(`@${domain}`) && lower.indexOf("@") > 0) {
    badge.textContent = `✓ Official @${domain}`;
    badge.className = "domain-badge valid";
  } else {
    badge.textContent = `Must end with @${domain}`;
    badge.className = "domain-badge invalid";
  }

  if (!lower.includes("@")) return;
  clearTimeout(_parseTimer);
  _parseTimer = setTimeout(async () => {
    try {
      const parsed = await apiJson(`/auth/parse-email?email=${encodeURIComponent(lower)}`);
      if (!state.editedFields.has("regFullName")) el("regFullName").value = parsed.full_name || "";
      if (!state.editedFields.has("regUnivId")) el("regUnivId").value = parsed.university_id || "";
      if (!state.editedFields.has("regDept") && parsed.department) el("regDept").value = parsed.department;
      if (!state.editedFields.has("regRole") && parsed.role) el("regRole").value = parsed.role;
      if (!state.editedFields.has("regBatchYear")) el("regBatchYear").value = parsed.batch_year ? String(parsed.batch_year) : "";
    } catch {
      // Ignore incomplete intermediate typing.
    }
  }, 180);
}

function openProfileModal() {
  const p = state.session?.profile;
  if (!p) return;
  el("profEmailLabel").textContent = p.email || "";
  el("profFullName").value = p.full_name || "";
  el("profUnivId").value = p.university_id || "";
  el("profDept").value = p.department || "CSE";
  el("profRole").value = p.role || "student";
  el("profBatchYear").value = p.batch_year ? String(p.batch_year) : "";
  el("profInterests").value = Array.isArray(p.interests) ? p.interests.join(", ") : "";
  el("profBio").value = p.bio || "";
  el("profNewPassword").value = "";
  el("profileStatus").classList.add("hidden");
  el("profileModal").classList.remove("hidden");
}

function bindAuthEvents() {
  async function handleOpenChatOrAuth(preferredTab = "signin") {
    if (state.session?.profile && state.session?.access_token) {
      await enterChatWorkspace(state.session.profile);
    } else {
      showAuthModal(preferredTab);
    }
  }

  el("navLoginBtn").addEventListener("click", () => showAuthModal("signin"));
  el("navAuthStatusBtn").addEventListener("click", openProfileModal);
  el("navTryChatBtn").addEventListener("click", () => handleOpenChatOrAuth("signin"));
  el("heroTryChatBtn").addEventListener("click", () => handleOpenChatOrAuth("signin"));
  el("heroSignInBtn").addEventListener("click", () => showAuthModal("register"));
  el("footerOpenChatBtn").addEventListener("click", () => handleOpenChatOrAuth("signin"));
  el("footerLoginBtn").addEventListener("click", () => showAuthModal("signin"));
  el("backToOverviewBtn").addEventListener("click", showLandingPage);
  el("closeAuthModalBtn").addEventListener("click", hideAuthModal);
  el("authModal").addEventListener("click", (e) => {
    if (e.target === el("authModal")) hideAuthModal();
  });

  el("authTabSignIn").addEventListener("click", () => {
    el("authTabSignIn").classList.add("active");
    el("authTabRegister").classList.remove("active");
    el("signInPane").classList.remove("hidden");
    el("registerPane").classList.add("hidden");
    setAuthMessage("");
  });
  el("authTabRegister").addEventListener("click", () => {
    el("authTabRegister").classList.add("active");
    el("authTabSignIn").classList.remove("active");
    el("registerPane").classList.remove("hidden");
    el("signInPane").classList.add("hidden");
    setAuthMessage("");
  });

  ["regFullName", "regUnivId", "regDept", "regRole", "regBatchYear"].forEach((id) => {
    el(id).addEventListener("input", () => state.editedFields.add(id));
  });
  el("regEmail").addEventListener("input", (e) => scheduleEmailParsePreview(e.target.value));

  el("signInPwdForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAuthMessage("");
    try {
      const email = requireInstitutionalEmail(el("loginEmail").value);
      const res = await apiJson("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password: el("loginPassword").value }),
      });
      saveStoredSession({
        access_token: res.access_token,
        profile: res.profile,
      });
      await enterChatWorkspace(res.profile);
    } catch (err) {
      setAuthMessage(err.message, true);
    }
  });

  el("registerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAuthMessage("");
    try {
      const email = requireInstitutionalEmail(el("regEmail").value);
      const pwd = el("regPassword").value;
      const pwd2 = el("regPasswordConfirm").value;
      if (pwd !== pwd2) throw new Error("Passwords do not match.");

      const batchRaw = el("regBatchYear").value.trim();
      const res = await apiJson("/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email,
          password: pwd,
          full_name: el("regFullName").value.trim() || null,
          university_id: el("regUnivId").value.trim() || null,
          department: el("regDept").value,
          role: el("regRole").value,
          batch_year: batchRaw ? Number(batchRaw) : null,
        }),
      });
      saveStoredSession({
        access_token: res.access_token,
        profile: res.profile,
      });
      await enterChatWorkspace(res.profile);
    } catch (err) {
      setAuthMessage(err.message, true);
    }
  });

  el("editProfileBtn").addEventListener("click", openProfileModal);
  el("closeProfileBtn").addEventListener("click", () => el("profileModal").classList.add("hidden"));
  el("profileModal").addEventListener("click", (e) => {
    if (e.target === el("profileModal")) el("profileModal").classList.add("hidden");
  });

  el("profileForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const status = el("profileStatus");
    status.textContent = "Saving...";
    status.classList.remove("hidden");
    try {
      const batchVal = el("profBatchYear").value.trim();
      const newPwd = el("profNewPassword").value;
      const interests = el("profInterests")
        .value.split(",")
        .map((x) => x.trim())
        .filter(Boolean);
      const updated = await apiJson("/auth/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: el("profFullName").value.trim(),
          university_id: el("profUnivId").value.trim() || null,
          department: el("profDept").value,
          role: el("profRole").value,
          batch_year: batchVal ? Number(batchVal) : null,
          interests,
          bio: el("profBio").value.trim() || null,
          new_password: newPwd || null,
        }),
      });
      saveStoredSession({ ...state.session, profile: updated });
      renderUserCard(updated);
      el("profNewPassword").value = "";
      status.textContent = "Profile saved successfully.";
    } catch (err) {
      status.textContent = `Save failed: ${err.message}`;
    }
  });

  el("signOutBtn").addEventListener("click", async () => {
    await apiJson("/auth/logout", { method: "POST" }).catch(() => null);
    showAuthScreen("Signed out successfully.", false);
  });
}

(async function init() {
  bindEvents();
  bindAuthEvents();
  loadLandingStats();
  state.authStatus = (await apiJson("/auth/status").catch(() => null)) || state.authStatus;
  if (state.session?.access_token) {
    try {
      const profile = await apiJson("/auth/profile");
      saveStoredSession({ ...state.session, profile });
      await enterChatWorkspace(profile);
      return;
    } catch {
      saveStoredSession(null);
    }
  }
  showLandingPage();
  if (window.location.pathname === "/login") {
    showAuthModal("signin");
  }
})();
