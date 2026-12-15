import React, { useEffect, useRef, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "../api";
import robotAssistant from "../assets/robot-assistant.jpg";
import {
  autoGrowTextarea,
  getKeyExcerpts,
  getStoredChatId,
  getStoredProviderMode,
  setStoredChatId,
  setStoredProviderMode,
  summarizeSources,
} from "../utils/chatHelpers";
import { MarkdownContent } from "../utils/markdown";

const STARTERS = [
  { label: "Greeting", q: "Hi" },
  { label: "General Concept", q: "What is RAG and why does a vector database matter?" },
  { label: "Paper Summary", q: "Summarize this PDF including objectives, methodology, dataset, results, and limitations." },
  { label: "Term Lookup", q: "What is semantic search?" },
];

export function AssistantView({ selectedPaperId, onSelectPaperId, health, notify }) {
  const [chats, setChats] = useState([]);
  const [activeChatId, setActiveChatId] = useState(() => getStoredChatId());
  const [messages, setMessages] = useState([]);
  const [docs, setDocs] = useState([]);
  const [comparePaperId, setComparePaperId] = useState("");
  const [fullDoc, setFullDoc] = useState(false);
  const [retrieveOnly, setRetrieveOnly] = useState(false);
  const [providerMode, setProviderMode] = useState(() => getStoredProviderMode());
  const [topK, setTopK] = useState(5);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [expandedSources, setExpandedSources] = useState({});

  const bottomRef = useRef(null);
  const composerRef = useRef(null);
  const activeChatPaperRef = useRef(null);
  const skipExternalResetRef = useRef(false);

  const toggleSources = (msgId) => {
    setExpandedSources((prev) => ({ ...prev, [msgId]: !prev[msgId] }));
  };

  const loadChats = async () => {
    try {
      const rows = await apiGet("/chat/conversations?limit=60");
      setChats(Array.isArray(rows) ? rows : []);
      return rows;
    } catch {
      return [];
    }
  };

  const loadDocs = async () => {
    try {
      const rows = await apiGet("/documents?limit=600");
      setDocs(Array.isArray(rows) ? rows : []);
    } catch {
      setDocs([]);
    }
  };

  const openChat = async (chatId) => {
    if (!chatId) {
      activeChatPaperRef.current = null;
      setActiveChatId(null);
      setMessages([]);
      setStoredChatId(null);
      return;
    }
    try {
      const detail = await apiGet(`/chat/conversations/${chatId}`);
      activeChatPaperRef.current = detail.paper_id ?? null;
      setActiveChatId(detail.id);
      setStoredChatId(detail.id);
      setMessages(Array.isArray(detail.messages) ? detail.messages : []);
      skipExternalResetRef.current = true;
      onSelectPaperId?.(detail.paper_id ?? null);
    } catch {
      activeChatPaperRef.current = null;
      setActiveChatId(null);
      setMessages([]);
      setStoredChatId(null);
    }
  };

  useEffect(() => {
    loadDocs();
    loadChats().then((list) => {
      const existing = activeChatId ? list.find((c) => c.id === activeChatId) : null;
      if (selectedPaperId) {
        activeChatPaperRef.current = selectedPaperId;
        if (existing && Number(existing.paper_id) === Number(selectedPaperId)) {
          openChat(existing.id);
        }
        return;
      }
      if (existing) {
        openChat(existing.id);
      } else if (activeChatId) {
        setActiveChatId(null);
        setStoredChatId(null);
      }
    });
  }, []);

  useEffect(() => {
    if (skipExternalResetRef.current) {
      skipExternalResetRef.current = false;
      return;
    }
    if (
      selectedPaperId &&
      activeChatId &&
      activeChatPaperRef.current !== selectedPaperId
    ) {
      activeChatPaperRef.current = selectedPaperId;
      setActiveChatId(null);
      setMessages([]);
      setComparePaperId("");
      setStoredChatId(null);
    }
  }, [selectedPaperId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  const handleNewChat = async () => {
    setError("");
    try {
      const created = await apiPost("/chat/conversations", {
        title: "New chat",
        paper_id: selectedPaperId || null,
      });
      activeChatPaperRef.current = created.paper_id ?? null;
      setActiveChatId(created.id);
      setStoredChatId(created.id);
      setMessages([]);
      await loadChats();
    } catch (err) {
      setError(`Could not create conversation: ${err.message}`);
    }
  };

  const handleDeleteChat = async (e, chatId) => {
    e.stopPropagation();
    try {
      await apiDelete(`/chat/conversations/${chatId}`);
      if (activeChatId === chatId) {
        activeChatPaperRef.current = null;
        setActiveChatId(null);
        setMessages([]);
        setStoredChatId(null);
      }
      await loadChats();
    } catch (err) {
      setError(`Could not delete conversation: ${err.message}`);
    }
  };

  const handlePaperChange = async (val) => {
    const newId = val ? Number(val) : null;
    activeChatPaperRef.current = newId;
    skipExternalResetRef.current = true;
    onSelectPaperId?.(newId);
    if (!newId) setComparePaperId("");
    if (activeChatId) {
      await apiPut(`/chat/conversations/${activeChatId}`, {
        paper_id: newId,
        clear_paper: newId === null,
      }).catch(() => { });
    }
  };

  const handleQuickPdfUpload = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    notify?.(`Uploading & indexing ${file.name}...`);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("visibility", "private");
      const res = await apiPost("/documents/upload", form);
      await loadDocs();
      if (res.paper_id) {
        await handlePaperChange(res.paper_id);
        notify?.(`PDF ready! Selected #${res.paper_id}: ${res.title}`);
      }
    } catch (err) {
      setError(`Upload failed: ${err.message}`);
    }
  };

  const sendQuestion = async (rawText) => {
    const question = rawText.trim();
    if (!question || sending) return;
    setError("");
    setSending(true);
    if (composerRef.current) {
      composerRef.current.style.height = "auto";
    }

    let chatId = activeChatId;
    const tempUserId = `temp-u-${Date.now()}`;
    try {
      if (!chatId) {
        const created = await apiPost("/chat/conversations", {
          title: "New chat",
          paper_id: selectedPaperId || null,
        });
        chatId = created.id;
        activeChatPaperRef.current = created.paper_id ?? null;
        setActiveChatId(chatId);
        setStoredChatId(chatId);
      }

      setMessages((prev) => [
        ...prev,
        { id: tempUserId, role: "user", content: question },
      ]);

      const compareIds =
        selectedPaperId && comparePaperId && Number(comparePaperId) !== Number(selectedPaperId)
          ? [Number(selectedPaperId), Number(comparePaperId)]
          : [];

      const res = await apiPost(`/chat/conversations/${chatId}/messages`, {
        question,
        paper_id: selectedPaperId || null,
        clear_paper: !selectedPaperId,
        compare_paper_ids: compareIds,
        full_document: fullDoc,
        retrieve_only: retrieveOnly,
        top_k: Number(topK),
        provider: providerMode,
      });

      setMessages((prev) => [
        ...prev,
        {
          id: `temp-a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          intent: res.intent,
          model: res.model,
          caption: res.note,
          sources: res.sources || [],
          verified_citations: res.verified_citations || [],
        },
      ]);
      await loadChats();
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== tempUserId));
      setInput((prev) => prev || question);
      setError(err.message);
    } finally {
      setSending(false);
    }
  };

  const llmInfo = health?.llm;

  return (
    <div className="assistant-shell">
      <aside className="assistant-threads">
        <button type="button" className="assistant-new-btn" onClick={handleNewChat}>
          <span>＋</span>
          <span>New chat</span>
        </button>

        <div className="field-label" style={{ marginTop: 14, color: "#737373" }}>
          Conversations
        </div>
        <div className="thread-list">
          {chats.length === 0 ? (
            <div className="page-sub" style={{ padding: 8, fontSize: 12, color: "#737373" }}>
              No saved chats yet.
            </div>
          ) : (
            chats.map((c) => (
              <div
                key={c.id}
                className={`thread-row ${c.id === activeChatId ? "active" : ""}`}
                onClick={() => openChat(c.id)}
              >
                <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {c.title}
                </span>
                <button
                  type="button"
                  className="btn-ghost"
                  style={{ padding: "2px 6px", color: "#737373" }}
                  onClick={(e) => handleDeleteChat(e, c.id)}
                  title="Delete conversation"
                >
                  🗑
                </button>
              </div>
            ))
          )}
        </div>
      </aside>

      <section className="assistant-main">
        <header className="assistant-topbar">
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", flex: 1 }}>
            <select
              className="assistant-select"
              style={{ maxWidth: 310 }}
              value={selectedPaperId || ""}
              onChange={(e) => handlePaperChange(e.target.value)}
              aria-label="Active Document"
            >
              <option value="">General AI (No PDF locked)</option>
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  #{d.id} {d.visibility === "private" ? "🔒" : "📄"} {d.title?.slice(0, 50)} ({d.page_count}p)
                </option>
              ))}
            </select>

            {selectedPaperId && (
              <select
                className="assistant-select"
                style={{ maxWidth: 215 }}
                value={comparePaperId}
                onChange={(e) => setComparePaperId(e.target.value)}
                aria-label="Compare with second paper"
              >
                <option value="">Compare with...</option>
                {docs
                  .filter((d) => Number(d.id) !== Number(selectedPaperId))
                  .map((d) => (
                    <option key={d.id} value={d.id}>
                      vs #{d.id} {d.title?.slice(0, 36)}
                    </option>
                  ))}
              </select>
            )}
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <select
              className="assistant-select"
              style={{ maxWidth: 210 }}
              value={providerMode}
              onChange={(e) => {
                setProviderMode(e.target.value);
                setStoredProviderMode(e.target.value);
              }}
              title="AI Model Routing Engine"
              aria-label="AI Engine"
            >
              <option value="auto">Auto (Qwen 3.5 + Gemini)</option>
              <option value="gemini">Gemini 3 Flash</option>
              <option value="lm_studio">Qwen 3.5-4B (Local)</option>
            </select>
            <button
              type="button"
              className={`assistant-chip ${fullDoc ? "active" : ""}`}
              onClick={() => setFullDoc((v) => !v)}
            >
              Whole paper
            </button>
            <button
              type="button"
              className={`assistant-chip ${retrieveOnly ? "active" : ""}`}
              onClick={() => setRetrieveOnly((v) => !v)}
            >
              Excerpts only
            </button>
            <span className="assistant-chip" style={{ cursor: "default", color: "#a3a3a3" }} title={llmInfo?.base_url || ""}>
              <span
                style={{
                  display: "inline-block",
                  width: 7,
                  height: 7,
                  borderRadius: "50%",
                  background: llmInfo?.reachable ? "#34d399" : "#f59e0b",
                  marginRight: 6,
                }}
              />
              {llmInfo?.reachable ? "Online" : "Offline"}
            </span>
          </div>
        </header>

        <div className="assistant-scroll">
          {messages.length === 0 ? (
            <div className="assistant-empty">
              <div className="robot-hero-ring">
                <img
                  src={robotAssistant}
                  alt="XYZ University Research AI Robot"
                  className="robot-hero-img"
                />
              </div>
              <h2>What are we researching today?</h2>
              <p className="page-sub" style={{ color: "#8e8e8e", maxWidth: 560, margin: "0 auto" }}>
                Ask technical questions directly, or select a PDF above for deep summaries, study questions,
                excerpt breakdowns, and comparisons.
              </p>

              <div className="assistant-starter-grid">
                {STARTERS.map((s) => (
                  <button
                    key={s.label}
                    type="button"
                    className="assistant-starter-btn"
                    onClick={() => sendQuestion(s.q)}
                  >
                    <strong style={{ display: "block", marginBottom: 4, fontSize: 13.5, color: "#f3f3f3" }}>
                      {s.label}
                    </strong>
                    <span style={{ fontSize: 12.5, color: "#8e8e8e", lineHeight: 1.4 }}>{s.q}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((m) => {
              const { sources, keyExcerpts } = getKeyExcerpts(m);
              // sources collapsed by default; only retrieval_only auto-expands
              const isOpen = expandedSources[m.id] === true || (expandedSources[m.id] === undefined && m.intent === "retrieval_only");

              return (
                <div key={m.id} className="msg-wrap">
                  {m.role === "user" ? (
                    <div className="msg-user">{m.content}</div>
                  ) : (
                    <div className="msg-assistant-row">
                      <div className="msg-avatar" title="Research Commons for XYZ University AI Assistant">
                        <img src={robotAssistant} alt="Robot AI Assistant" />
                      </div>
                      <div className="msg-assistant">
                        <MarkdownContent content={m.content} />

                        {(m.model || sources.length > 0) && (
                          <div className="msg-meta-subtle">
                            {m.model && <span>{m.model}</span>}
                            {sources.length > 0 && (
                              <>
                                <span style={{ color: "#737373" }}>·</span>
                                <span style={{ color: "#737373" }}>{summarizeSources(sources)}</span>
                                <button
                                  type="button"
                                  className="sources-toggle-btn"
                                  onClick={() => toggleSources(m.id)}
                                >
                                  {isOpen ? "▲ Hide sources" : `📄 ${keyExcerpts.length} source${keyExcerpts.length !== 1 ? "s" : ""}`}
                                </button>
                              </>
                            )}
                          </div>
                        )}

                        {isOpen && keyExcerpts.length > 0 && (
                          <div className="sources-drawer">
                            {keyExcerpts.map((src, idx) => (
                              <div key={`${m.id}-ex-${idx}`} className="source-item">
                                <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 4, color: "#e5e5e5" }}>
                                  <strong>{src.title}</strong>
                                  <span style={{ color: "#8e8e8e", whiteSpace: "nowrap" }}>
                                    p. {src.page_start}
                                    {src.page_end > src.page_start ? `-${src.page_end}` : ""}
                                  </span>
                                </div>
                                <div style={{ color: "#a3a3a3", lineHeight: 1.5 }}>
                                  {src.passage?.slice(0, 280)}
                                  {(src.passage?.length || 0) > 280 ? "..." : ""}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })
          )}

          {sending && (
            <div className="msg-wrap">
              <div className="msg-assistant-row">
                <div className="msg-avatar">
                  <img src={robotAssistant} alt="Robot AI Assistant" />
                </div>
                <div className="msg-assistant" style={{ color: "#8e8e8e", paddingTop: 6 }}>
                  Thinking...
                </div>
              </div>
            </div>
          )}
          {error && (
            <div className="msg-wrap">
              <div className="alert alert-error">{error}</div>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <footer className="assistant-composer">
          <form
            className="composer-box"
            onSubmit={(e) => {
              e.preventDefault();
              const val = input;
              setInput("");
              sendQuestion(val);
            }}
          >
            <label className="btn-ghost" title="Attach & index PDF" style={{ cursor: "pointer", color: "#a3a3a3", padding: "6px 8px" }}>
              📎
              <input type="file" accept=".pdf,application/pdf" style={{ display: "none" }} onChange={handleQuickPdfUpload} />
            </label>
            <textarea
              ref={composerRef}
              rows={1}
              className="composer-input"
              placeholder={
                selectedPaperId
                  ? "Ask anything about this paper..."
                  : "Message Research Commons for XYZ University AI Assistant..."
              }
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                autoGrowTextarea(e.target, 160);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  const val = input;
                  setInput("");
                  sendQuestion(val);
                }
              }}
            />
            <select
              className="assistant-select"
              style={{ width: 68, padding: "5px 8px", fontSize: 12 }}
              value={topK}
              onChange={(e) => setTopK(Number(e.target.value))}
              title="Top-k passages"
            >
              {[3, 5, 8, 10].map((k) => (
                <option key={k} value={k}>
                  k={k}
                </option>
              ))}
            </select>
            <button
              type="submit"
              className="composer-send-btn"
              disabled={sending || !input.trim()}
              title="Send message"
            >
              ↑
            </button>
          </form>
        </footer>
      </section>
    </div>
  );
}
