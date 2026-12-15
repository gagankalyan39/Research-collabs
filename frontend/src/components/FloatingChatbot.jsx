import React, { useEffect, useRef, useState } from "react";
import { apiGet, apiPost, apiPut } from "../api";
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

/**
 * Floating bottom-right Robot AI Research Chatbot widget.
 * Keeps conversation persistence and selected engine synced with AssistantView.
 */
export function FloatingChatbot({
  open,
  onToggle,
  selectedPaperId,
  onSelectPaperId,
  onExpandWorkspace,
  health,
  notify,
}) {
  const [activeChatId, setActiveChatId] = useState(() => getStoredChatId());
  const [messages, setMessages] = useState([]);
  const [docs, setDocs] = useState([]);
  const [providerMode, setProviderMode] = useState(() => getStoredProviderMode());
  const [fullDoc, setFullDoc] = useState(false);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [expandedSources, setExpandedSources] = useState({});

  const bottomRef = useRef(null);
  const composerRef = useRef(null);
  const loadedChatPaperRef = useRef(null);
  const skipPaperSyncRef = useRef(false);

  const loadDocs = async () => {
    try {
      const rows = await apiGet("/documents?limit=250");
      setDocs(Array.isArray(rows) ? rows : []);
    } catch {
      setDocs([]);
    }
  };

  const openChat = async (chatId) => {
    if (!chatId) {
      loadedChatPaperRef.current = null;
      setActiveChatId(null);
      setMessages([]);
      setStoredChatId(null);
      return;
    }
    try {
      const detail = await apiGet(`/chat/conversations/${chatId}`);
      const detailPaperId = detail.paper_id ?? null;
      loadedChatPaperRef.current = detailPaperId;
      setActiveChatId(detail.id);
      setStoredChatId(detail.id);
      setMessages(Array.isArray(detail.messages) ? detail.messages : []);
      if (detailPaperId !== selectedPaperId) {
        skipPaperSyncRef.current = true;
        onSelectPaperId?.(detailPaperId);
      }
    } catch {
      loadedChatPaperRef.current = null;
      setActiveChatId(null);
      setMessages([]);
      setStoredChatId(null);
    }
  };

  useEffect(() => {
    if (!open) return;
    loadDocs();
    if (skipPaperSyncRef.current) {
      skipPaperSyncRef.current = false;
      return;
    }
    const savedId = getStoredChatId();
    if (selectedPaperId) {
      if (savedId && loadedChatPaperRef.current === selectedPaperId) {
        openChat(savedId);
      } else if (savedId && loadedChatPaperRef.current === null && activeChatId === savedId) {
        // Check if stored chat already belongs to this requested paper
        apiGet(`/chat/conversations/${savedId}`)
          .then((detail) => {
            if (detail.paper_id === selectedPaperId) {
              loadedChatPaperRef.current = detail.paper_id;
              setMessages(Array.isArray(detail.messages) ? detail.messages : []);
            } else {
              loadedChatPaperRef.current = selectedPaperId;
              setActiveChatId(null);
              setMessages([]);
            }
          })
          .catch(() => {
            setActiveChatId(null);
            setMessages([]);
          });
      } else {
        loadedChatPaperRef.current = selectedPaperId;
        setActiveChatId(null);
        setMessages([]);
      }
    } else if (savedId) {
      openChat(savedId);
    }
  }, [open, selectedPaperId]);

  useEffect(() => {
    if (open) {
      bottomRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, sending, open]);

  const handleNewChat = async () => {
    setError("");
    try {
      const created = await apiPost("/chat/conversations", {
        title: "New chat",
        paper_id: selectedPaperId || null,
      });
      loadedChatPaperRef.current = created.paper_id ?? null;
      setActiveChatId(created.id);
      setStoredChatId(created.id);
      setMessages([]);
    } catch (err) {
      setError(`Could not start chat: ${err.message}`);
    }
  };

  const handlePaperChange = async (val) => {
    const newId = val ? Number(val) : null;
    loadedChatPaperRef.current = newId;
    skipPaperSyncRef.current = true;
    if (activeChatId) {
      await apiPut(`/chat/conversations/${activeChatId}`, {
        paper_id: newId,
        clear_paper: newId === null,
      }).catch(() => {});
    }
    onSelectPaperId?.(newId);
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
    const tempUserId = `bot-u-${Date.now()}`;
    try {
      if (!chatId) {
        const created = await apiPost("/chat/conversations", {
          title: "New chat",
          paper_id: selectedPaperId || null,
        });
        chatId = created.id;
        loadedChatPaperRef.current = created.paper_id ?? null;
        setActiveChatId(chatId);
        setStoredChatId(chatId);
      }

      setMessages((prev) => [...prev, { id: tempUserId, role: "user", content: question }]);

      const res = await apiPost(`/chat/conversations/${chatId}/messages`, {
        question,
        paper_id: selectedPaperId || null,
        clear_paper: !selectedPaperId,
        full_document: fullDoc,
        retrieve_only: false,
        top_k: 5,
        provider: providerMode,
      });

      setMessages((prev) => [
        ...prev,
        {
          id: `bot-a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          intent: res.intent,
          model: res.model,
          sources: res.sources || [],
          verified_citations: res.verified_citations || [],
        },
      ]);
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== tempUserId));
      setInput((prev) => prev || question);
      setError(err.message);
    } finally {
      setSending(false);
    }
  };

  const llmInfo = health?.llm;
  const starters = selectedPaperId
    ? [
        { label: "Summarize PDF", q: "Summarize this PDF including objectives, methods, results, and limitations." },
        { label: "Key Contributions", q: "What are the main contributions of this paper?" },
        { label: "Study Questions", q: "Generate 5 clear conceptual questions from this paper with concise answers." },
      ]
    : [
        { label: "Greeting", q: "Hi" },
        { label: "Explain RAG", q: "What is RAG and why does a vector database matter?" },
        { label: "Research Help", q: "What is attention in transformers?" },
      ];

  if (!open) {
    return (
      <button
        type="button"
        className="bot-launcher"
        onClick={() => onToggle(true)}
        aria-label="Open XYZ University AI Robot Assistant"
      >
        <span className="bot-avatar-ring">
          <img src={robotAssistant} alt="Robot AI Assistant" />
          <span className={`bot-online-dot ${llmInfo?.reachable ? "online" : ""}`} />
        </span>
        <span className="bot-launcher-copy">
          <strong>Ask Research AI</strong>
          <span>
            {selectedPaperId
              ? `Paper #${selectedPaperId} locked`
              : llmInfo?.reachable
                ? "Gemini · Qwen ready"
                : "Chat & PDF Q&A"}
          </span>
        </span>
      </button>
    );
  }

  return (
    <section className="bot-drawer" aria-label="Floating AI Research Assistant">
      <header className="bot-drawer-head">
        <div className="bot-head-identity">
          <span className="bot-avatar-ring sm">
            <img src={robotAssistant} alt="Robot AI Assistant" />
            <span className={`bot-online-dot ${llmInfo?.reachable ? "online" : ""}`} />
          </span>
          <div>
            <div className="bot-head-title">XYZ Research AI Assistant</div>
            <div className="bot-head-sub">
              {selectedPaperId
                ? `Paper #${selectedPaperId} · Dual LLM + RAG`
                : llmInfo?.reachable
                  ? "Dual Engine · General & PDF Q&A"
                  : "Local & Cloud AI Assistant"}
            </div>
          </div>
        </div>

        <div className="bot-head-actions">
          <button type="button" className="bot-icon-btn" onClick={handleNewChat} title="New chat">
            ＋
          </button>
          <button
            type="button"
            className="bot-icon-btn"
            onClick={onExpandWorkspace}
            title="Expand to full AI Workspace"
          >
            ↗
          </button>
          <button
            type="button"
            className="bot-icon-btn"
            onClick={() => onToggle(false)}
            title="Minimize assistant"
          >
            ✕
          </button>
        </div>
      </header>

      <div className="bot-context-strip">
        <select
          className="assistant-select bot-paper-select"
          value={selectedPaperId || ""}
          onChange={(e) => handlePaperChange(e.target.value)}
          aria-label="Paper context"
        >
          <option value="">General AI (All topics)</option>
          {docs.map((d) => (
            <option key={d.id} value={d.id}>
              #{d.id} {d.title?.slice(0, 34)} ({d.page_count}p)
            </option>
          ))}
        </select>
        <select
          className="assistant-select bot-engine-select"
          value={providerMode}
          onChange={(e) => {
            setProviderMode(e.target.value);
            setStoredProviderMode(e.target.value);
          }}
          aria-label="AI Engine"
        >
          <option value="auto">Auto</option>
          <option value="gemini">Gemini</option>
          <option value="lm_studio">Qwen 3.5</option>
        </select>
        <button
          type="button"
          className={`assistant-chip ${fullDoc ? "active" : ""}`}
          onClick={() => setFullDoc((v) => !v)}
          title="Include full paper excerpts"
        >
          Full PDF
        </button>
      </div>

      <div className="bot-drawer-messages">
        {messages.length === 0 ? (
          <div className="bot-empty">
            <div className="robot-hero-ring sm">
              <img src={robotAssistant} alt="Robot AI Assistant" className="robot-hero-img" />
            </div>
            <h3>How can I help with your research?</h3>
            <p>Ask general academic questions or pick a PDF above to summarize and analyze.</p>
            <div className="bot-starter-pills">
              {starters.map((s) => (
                <button
                  key={s.label}
                  type="button"
                  className="bot-starter-chip"
                  onClick={() => sendQuestion(s.q)}
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m) => {
            const { sources, keyExcerpts } = getKeyExcerpts(m);
            const isOpen =
              expandedSources[m.id] === true ||
              (expandedSources[m.id] === undefined && m.intent === "retrieval_only");
            return (
              <div key={m.id} className="bot-msg-item">
                {m.role === "user" ? (
                  <div className="msg-user bot-user-bubble">{m.content}</div>
                ) : (
                  <div className="msg-assistant-row bot-assistant-row">
                    <div className="msg-avatar sm" title="Research Commons for XYZ University AI Assistant">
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
                                onClick={() =>
                                  setExpandedSources((prev) => ({ ...prev, [m.id]: !prev[m.id] }))
                                }
                              >
                                {isOpen
                                  ? "▲ Hide sources"
                                  : `📄 ${keyExcerpts.length} source${keyExcerpts.length !== 1 ? "s" : ""}`}
                              </button>
                            </>
                          )}
                        </div>
                      )}
                      {isOpen && keyExcerpts.length > 0 && (
                        <div className="sources-drawer">
                          {keyExcerpts.map((src, idx) => (
                            <div key={`${m.id}-bex-${idx}`} className="source-item">
                              <div style={{ display: "flex", justifyContent: "space-between", gap: 6, marginBottom: 3 }}>
                                <strong>{src.title}</strong>
                                <span style={{ color: "#8e8e8e", whiteSpace: "nowrap" }}>
                                  p. {src.page_start}
                                </span>
                              </div>
                              <div style={{ color: "#a3a3a3", lineHeight: 1.45 }}>
                                {src.passage?.slice(0, 200)}
                                {(src.passage?.length || 0) > 200 ? "..." : ""}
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
          <div className="msg-assistant-row bot-assistant-row">
            <div className="msg-avatar sm">
              <img src={robotAssistant} alt="Robot AI Assistant" />
            </div>
            <div className="msg-assistant" style={{ color: "#8e8e8e", paddingTop: 4 }}>
              Thinking...
            </div>
          </div>
        )}
        {error && <div className="alert alert-error">{error}</div>}
        <div ref={bottomRef} />
      </div>

      <footer className="bot-drawer-composer">
        <form
          className="composer-box bot-composer-box"
          onSubmit={(e) => {
            e.preventDefault();
            const val = input;
            setInput("");
            sendQuestion(val);
          }}
        >
          <label
            className="btn-ghost"
            title="Attach & index PDF"
            style={{ cursor: "pointer", color: "#a3a3a3", padding: "4px 6px" }}
          >
            📎
            <input
              type="file"
              accept=".pdf,application/pdf"
              style={{ display: "none" }}
              onChange={handleQuickPdfUpload}
            />
          </label>
          <textarea
            ref={composerRef}
            rows={1}
            className="composer-input bot-composer-input"
            placeholder={selectedPaperId ? "Ask about this paper..." : "Ask anything..."}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              autoGrowTextarea(e.target, 110);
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
          <button
            type="submit"
            className="composer-send-btn"
            disabled={sending || !input.trim()}
            title="Send"
          >
            ↑
          </button>
        </form>
      </footer>
    </section>
  );
}
