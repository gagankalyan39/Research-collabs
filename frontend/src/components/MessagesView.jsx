import React, { useEffect, useRef, useState } from "react";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  formatBytes,
  formatRelativeDate,
  getAuthToken,
} from "../api";

export function MessagesView({
  user,
  initialPeerUserId,
  initialConversationId,
  onClearInitialTarget,
  onOpenProfile,
  onOpenPaper,
  onOpenPost,
  onUnreadDelta,
  notify,
}) {
  const [conversations, setConversations] = useState([]);
  const [showArchived, setShowArchived] = useState(false);
  const [searchQ, setSearchQ] = useState("");
  const [activeConvId, setActiveConvId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingThread, setLoadingThread] = useState(false);

  const [msgText, setMsgText] = useState("");
  const [attFile, setAttFile] = useState(null);
  const [sending, setSending] = useState(false);

  // Start new conversation modal
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [researchers, setResearchers] = useState([]);
  const [researcherQ, setResearcherQ] = useState("");

  const bottomRef = useRef(null);
  const activeConvRef = useRef(null);
  activeConvRef.current = activeConvId;

  const loadConversations = async (archived = showArchived, q = searchQ) => {
    try {
      const qs = new URLSearchParams({ archived: String(archived) });
      if (q.trim()) qs.set("q", q.trim());
      const rows = await apiGet(`/messages/conversations?${qs.toString()}`);
      const list = Array.isArray(rows) ? rows : [];
      setConversations(list);
      const totalUnread = list.reduce((acc, c) => acc + Number(c.unread_count || 0), 0);
      onUnreadDelta?.(totalUnread);
      if (!activeConvRef.current && list[0]?.id && !initialConversationId && !initialPeerUserId) {
        setActiveConvId(list[0].id);
      }
    } catch {
      // Ignore
    } finally {
      setLoadingList(false);
    }
  };

  const loadThread = async (convId, { markRead = true } = {}) => {
    if (!convId) {
      setDetail(null);
      return;
    }
    setLoadingThread(true);
    try {
      const data = await apiGet(`/messages/conversations/${convId}`);
      setDetail(data);
      if (markRead) {
        await apiPost(`/messages/conversations/${convId}/read`, {}).catch(() => {});
        setConversations((prev) => prev.map((c) => (c.id === convId ? { ...c, unread_count: 0 } : c)));
      }
      setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 60);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setLoadingThread(false);
    }
  };

  useEffect(() => {
    loadConversations();
  }, [showArchived]);

  useEffect(() => {
    if (initialPeerUserId) {
      apiPost("/messages/conversations", { target_user_id: initialPeerUserId })
        .then((conv) => {
          setActiveConvId(conv.id);
          loadConversations(false, "");
          onClearInitialTarget?.();
        })
        .catch((err) => {
          notify?.(err.message);
          onClearInitialTarget?.();
        });
    } else if (initialConversationId) {
      setActiveConvId(Number(initialConversationId));
      onClearInitialTarget?.();
    }
  }, [initialPeerUserId, initialConversationId]);

  useEffect(() => {
    if (activeConvId) {
      loadThread(activeConvId);
    }
  }, [activeConvId]);

  // Listen to WebSocket live events + 10s fallback poll
  useEffect(() => {
    const onWsEvent = (ev) => {
      const d = ev.detail;
      if (!d) return;
      if (d.type === "dm_message") {
        loadConversations(showArchived, searchQ);
        if (Number(d.conversation_id) === Number(activeConvRef.current)) {
          setDetail((prev) => {
            if (!prev) return prev;
            const exists = (prev.messages || []).some((m) => m.id === d.message?.id);
            if (exists) return prev;
            return { ...prev, messages: [...(prev.messages || []), d.message] };
          });
          apiPost(`/messages/conversations/${d.conversation_id}/read`, {}).catch(() => {});
          setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 60);
        }
      } else if (d.type === "dm_read" && Number(d.conversation_id) === Number(activeConvRef.current)) {
        setDetail((prev) => (prev ? { ...prev, peer_last_read_at: d.last_read_at } : prev));
      }
    };
    window.addEventListener("crc:ws_event", onWsEvent);
    const timer = setInterval(() => {
      loadConversations(showArchived, searchQ);
      if (activeConvRef.current) loadThread(activeConvRef.current, { markRead: false });
    }, 10000);
    return () => {
      window.removeEventListener("crc:ws_event", onWsEvent);
      clearInterval(timer);
    };
  }, [showArchived, searchQ]);

  const handleSend = async (e) => {
    e.preventDefault();
    if (!activeConvId || sending || (!msgText.trim() && !attFile)) return;
    setSending(true);
    const clientMsgId = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `msg_${Date.now()}`;
    try {
      let sent;
      if (attFile) {
        const fd = new FormData();
        fd.append("file", attFile);
        fd.append("body", msgText.trim());
        fd.append("client_msg_id", clientMsgId);
        sent = await apiPost(`/messages/conversations/${activeConvId}/attachments`, fd);
      } else {
        sent = await apiPost(`/messages/conversations/${activeConvId}/messages`, {
          body: msgText.trim(),
          content_type: "text",
          client_msg_id: clientMsgId,
        });
      }
      setMsgText("");
      setAttFile(null);
      setDetail((prev) => {
        if (!prev) return prev;
        const exists = (prev.messages || []).some((m) => m.id === sent.id);
        return exists ? prev : { ...prev, messages: [...(prev.messages || []), sent] };
      });
      loadConversations(showArchived, searchQ);
      setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSending(false);
    }
  };

  const handleArchiveToggle = async () => {
    if (!activeConvId || !detail) return;
    try {
      await apiPatch(`/messages/conversations/${activeConvId}`, { archived: !detail.archived });
      notify?.(detail.archived ? "Conversation moved to Inbox." : "Conversation archived.");
      setActiveConvId(null);
      setDetail(null);
      loadConversations(showArchived, searchQ);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleDeleteForMe = async () => {
    if (!activeConvId) return;
    try {
      await apiDelete(`/messages/conversations/${activeConvId}`);
      notify?.("Conversation cleared for your view.");
      setActiveConvId(null);
      setDetail(null);
      loadConversations(showArchived, searchQ);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleBlockPeer = async () => {
    if (!detail?.peer?.user_id) return;
    try {
      if (detail.is_blocked_by_viewer) {
        await apiDelete(`/users/${detail.peer.user_id}/block`);
        notify?.(`Unblocked ${detail.peer.full_name}.`);
      } else {
        await apiPost(`/users/${detail.peer.user_id}/block`, {});
        notify?.(`Blocked ${detail.peer.full_name}.`);
      }
      loadThread(activeConvId, { markRead: false });
    } catch (err) {
      notify?.(err.message);
    }
  };

  const openNewChatModal = async () => {
    setNewChatOpen(true);
    try {
      const rows = await apiGet("/researchers?limit=50");
      setResearchers((Array.isArray(rows) ? rows : []).filter((r) => r.user_id && r.user_id !== user?.user_id));
    } catch {
      setResearchers([]);
    }
  };

  const startConversationWith = async (targetUid) => {
    try {
      const conv = await apiPost("/messages/conversations", { target_user_id: targetUid });
      setNewChatOpen(false);
      setShowArchived(false);
      setActiveConvId(conv.id);
      loadConversations(false, "");
    } catch (err) {
      notify?.(err.message);
    }
  };

  const renderSharedCard = (m) => {
    const p = m.shared_payload || {};
    if (m.content_type === "text" || (!p.title && !p.url && !p.paper_id && !p.post_id)) return null;
    return (
      <div style={{ marginTop: 6, padding: "8px 10px", background: "rgba(0,0,0,0.28)", borderRadius: 10, border: "1px solid var(--border)" }}>
        <div className="tag-pill" style={{ fontSize: 10.5, marginBottom: 4 }}>{m.content_type.replace("_", " ")}</div>
        <div style={{ fontWeight: 700, fontSize: 13 }}>{p.title || "Shared Reference"}</div>
        {p.subtitle && <div className="page-sub" style={{ fontSize: 11.5 }}>{p.subtitle}</div>}
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
          {p.paper_id && (
            <button type="button" className="btn-secondary" style={{ fontSize: 11.5, padding: "4px 8px" }} onClick={() => onOpenPaper?.(p.paper_id)}>
              Open Paper ↗
            </button>
          )}
          {p.post_id && (
            <button type="button" className="btn-secondary" style={{ fontSize: 11.5, padding: "4px 8px" }} onClick={() => onOpenPost?.(p.post_id)}>
              Open Post ↗
            </button>
          )}
          {p.user_id && (
            <button type="button" className="btn-secondary" style={{ fontSize: 11.5, padding: "4px 8px" }} onClick={() => onOpenProfile?.(p.user_id)}>
              View Profile ↗
            </button>
          )}
          {p.url && (
            <a href={p.url} target="_blank" rel="noopener noreferrer" className="btn-secondary" style={{ fontSize: 11.5, padding: "4px 8px" }}>
              Open Link ↗
            </a>
          )}
        </div>
      </div>
    );
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Private Messages</h1>
          <p className="page-sub">
            1-to-1 encrypted-in-transit research discussions with read receipts, shared paper cards, and file attachments.
          </p>
        </div>
        <button type="button" className="btn-primary" onClick={openNewChatModal}>
          + New Message
        </button>
      </div>

      <div className="assistant-shell" style={{ height: "calc(100vh - 220px)", minHeight: 520 }}>
        {/* Left Thread List */}
        <aside className="assistant-threads" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", gap: 6 }}>
            <button type="button" className={`tab-chip ${!showArchived ? "active" : ""}`} style={{ flex: 1, fontSize: 12 }} onClick={() => setShowArchived(false)}>
              Inbox
            </button>
            <button type="button" className={`tab-chip ${showArchived ? "active" : ""}`} style={{ flex: 1, fontSize: 12 }} onClick={() => setShowArchived(true)}>
              Archived
            </button>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              loadConversations(showArchived, searchQ);
            }}
          >
            <input
              className="input"
              placeholder="Search conversations..."
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
            />
          </form>

          <div style={{ overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 6 }}>
            {loadingList ? (
              <p className="page-sub">Loading...</p>
            ) : conversations.length === 0 ? (
              <p className="page-sub" style={{ fontSize: 12.5 }}>No conversations in this view.</p>
            ) : (
              conversations.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className={`assistant-thread-item ${activeConvId === c.id ? "active" : ""}`}
                  style={{ width: "100%", textAlign: "left" }}
                  onClick={() => setActiveConvId(c.id)}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                    <span style={{ fontWeight: 700, fontSize: 13 }}>{c.peer?.full_name}</span>
                    {c.unread_count > 0 && <span className="notif-badge">{c.unread_count}</span>}
                  </div>
                  <div className="page-sub" style={{ fontSize: 11.5, marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {c.last_message?.body || "Start a conversation"}
                  </div>
                </button>
              ))
            )}
          </div>
        </aside>

        {/* Right Conversation Thread */}
        <section style={{ display: "flex", flexDirection: "column", minHeight: 0, background: "var(--surface)" }}>
          {!activeConvId || !detail ? (
            <div style={{ padding: 28, textAlign: "center", margin: "auto" }}>
              <p className="page-sub">Select a conversation or click “+ New Message” to message a researcher.</p>
            </div>
          ) : (
            <>
              <div style={{ padding: "12px 16px", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <div>
                  <button type="button" className="post-author-btn" style={{ fontSize: 15.5 }} onClick={() => onOpenProfile?.(detail.peer?.user_id)}>
                    {detail.peer?.full_name}
                  </button>
                  <div className="page-sub" style={{ fontSize: 12 }}>
                    {detail.peer?.department} · {detail.peer?.role}
                    {detail.peer_last_read_at ? ` · Seen ${formatRelativeDate(detail.peer_last_read_at)}` : ""}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  <button type="button" className="btn-ghost" style={{ fontSize: 12 }} onClick={handleArchiveToggle}>
                    {detail.archived ? "Unarchive" : "Archive"}
                  </button>
                  <button type="button" className="btn-ghost" style={{ fontSize: 12 }} onClick={handleBlockPeer}>
                    {detail.is_blocked_by_viewer ? "Unblock" : "Block"}
                  </button>
                  <button type="button" className="btn-ghost" style={{ fontSize: 12, color: "var(--danger)" }} onClick={handleDeleteForMe}>
                    Delete
                  </button>
                </div>
              </div>

              <div style={{ flex: 1, overflowY: "auto", padding: 16, display: "flex", flexDirection: "column", gap: 10 }}>
                {loadingThread && (detail.messages || []).length === 0 ? (
                  <p className="page-sub">Loading messages...</p>
                ) : (
                  (detail.messages || []).map((m) => {
                    const isMine = m.sender_user_id === user?.user_id;
                    return (
                      <div
                        key={m.id}
                        style={{
                          alignSelf: isMine ? "flex-end" : "flex-start",
                          maxWidth: "74%",
                          padding: "10px 14px",
                          borderRadius: 14,
                          background: isMine ? "rgba(226, 179, 59, 0.16)" : "var(--surface-2)",
                          border: isMine ? "1px solid rgba(226, 179, 59, 0.35)" : "1px solid var(--border)",
                        }}
                      >
                        <div style={{ fontSize: 13.5, whiteSpace: "pre-wrap" }}>{m.body}</div>
                        {renderSharedCard(m)}
                        {(m.attachments || []).map((att) => (
                          <div key={att.id} style={{ marginTop: 6 }}>
                            <a
                              href={`${att.url}?token=${encodeURIComponent(getAuthToken())}`}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="paper-attach-pill"
                              style={{ marginBottom: 0, display: "inline-flex" }}
                            >
                              📎 {att.file_name} ({formatBytes(att.size_bytes)})
                            </a>
                          </div>
                        ))}
                        <div className="page-sub" style={{ fontSize: 10.5, marginTop: 4, textAlign: isMine ? "right" : "left" }}>
                          {formatRelativeDate(m.created_at)}
                        </div>
                      </div>
                    );
                  })
                )}
                <div ref={bottomRef} />
              </div>

              {(detail.is_blocked_by_viewer || detail.has_blocked_viewer) ? (
                <div style={{ padding: 12, borderTop: "1px solid var(--border)" }}>
                  <div className="alert alert-error" style={{ margin: 0 }}>
                    Messaging is disabled because one participant has blocked the other.
                  </div>
                </div>
              ) : (
                <form onSubmit={handleSend} style={{ padding: 12, borderTop: "1px solid var(--border)", display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <label className="btn-secondary" style={{ fontSize: 12, padding: "8px 10px", cursor: "pointer" }} title="Attach PDF, image, text, CSV or JSON">
                    📎 {attFile ? attFile.name.slice(0, 16) : "Attach"}
                    <input
                      type="file"
                      style={{ display: "none" }}
                      accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.md,.csv,.json"
                      onChange={(e) => setAttFile(e.target.files?.[0] || null)}
                    />
                  </label>
                  <input
                    className="input"
                    style={{ flex: 1, minWidth: 200 }}
                    placeholder="Write a message..."
                    value={msgText}
                    onChange={(e) => setMsgText(e.target.value)}
                  />
                  <button type="submit" className="btn-primary" disabled={sending || (!msgText.trim() && !attFile)}>
                    {sending ? "Sending..." : "Send"}
                  </button>
                </form>
              )}
            </>
          )}
        </section>
      </div>

      {newChatOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setNewChatOpen(false)}>
          <div className="modal-panel" style={{ maxWidth: 460 }}>
            <div className="modal-head">
              <h2 style={{ margin: 0, fontSize: 18 }}>Start Private Conversation</h2>
              <button type="button" className="btn-ghost" onClick={() => setNewChatOpen(false)}>✕</button>
            </div>
            <input
              className="input"
              placeholder="Search researcher by name or dept..."
              value={researcherQ}
              onChange={(e) => setResearcherQ(e.target.value)}
              style={{ marginBottom: 10 }}
            />
            <div style={{ maxHeight: 300, overflowY: "auto", display: "flex", flexDirection: "column", gap: 6 }}>
              {researchers
                .filter((r) => !researcherQ.trim() || `${r.name} ${r.department}`.toLowerCase().includes(researcherQ.toLowerCase()))
                .map((r) => (
                  <button
                    key={r.user_id}
                    type="button"
                    className="card"
                    style={{ background: "var(--surface-2)", padding: 10, textAlign: "left", cursor: "pointer" }}
                    onClick={() => startConversationWith(r.user_id)}
                  >
                    <div style={{ fontWeight: 700 }}>{r.name}</div>
                    <div className="page-sub" style={{ fontSize: 12 }}>{r.department} · {r.role}</div>
                  </button>
                ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
