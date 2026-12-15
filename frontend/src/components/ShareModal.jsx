import React, { useEffect, useState } from "react";
import { apiGet, apiPost, copyTextToClipboard } from "../api";

export function ShareModal({ item, onClose, onShared, notify }) {
  const [targetType, setTargetType] = useState("friend"); // friend | conversation | group | copy_link
  const [friends, setFriends] = useState([]);
  const [conversations, setConversations] = useState([]);
  const [groups, setGroups] = useState([]);
  const [selectedFriends, setSelectedFriends] = useState(new Set());
  const [selectedConvId, setSelectedConvId] = useState("");
  const [selectedGroupId, setSelectedGroupId] = useState("");
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const isPrivatePdf =
    (item?.content_type === "paper" || item?.content_type === "document") &&
    item?.visibility === "private";

  useEffect(() => {
    Promise.all([
      apiGet("/friends").catch(() => []),
      apiGet("/messages/conversations").catch(() => []),
      apiGet("/groups?mine=true").catch(() => ({ groups: [] })),
    ])
      .then(([fr, convs, grpRes]) => {
        setFriends(Array.isArray(fr) ? fr : []);
        const convList = Array.isArray(convs) ? convs : [];
        setConversations(convList);
        if (convList[0]?.id) setSelectedConvId(String(convList[0].id));
        const gList = Array.isArray(grpRes?.groups) ? grpRes.groups : [];
        setGroups(gList);
        if (gList[0]?.id) setSelectedGroupId(String(gList[0].id));
      })
      .finally(() => setLoading(false));
  }, []);

  if (!item) return null;

  const platformLink = (() => {
    if (typeof window === "undefined") return "";
    const origin = window.location.origin;
    if (item.content_type === "post" && item.content_id) return `${origin}/feed?post=${item.content_id}`;
    if (item.content_type === "paper" && item.content_id) return `${origin}/library?doc=${item.content_id}`;
    if (item.content_type === "profile" && item.content_id) return `${origin}/profile/${item.content_id}`;
    return item.url || window.location.href;
  })();

  const toggleFriend = (uid) => {
    setSelectedFriends((prev) => {
      const next = new Set(prev);
      if (next.has(uid)) next.delete(uid);
      else next.add(uid);
      return next;
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (busy || isPrivatePdf) return;
    setError("");
    setBusy(true);
    try {
      const payload = {
        title: item.title || "Research Item",
        subtitle: item.subtitle || "",
        url: item.url || platformLink,
        paper_id: item.paper_id || null,
        post_id: item.post_id || null,
        user_id: item.user_id || null,
        doi: item.doi || null,
        arxiv_id: item.arxiv_id || null,
        source: item.source || null,
        authors: item.authors || [],
      };

      if (targetType === "copy_link") {
        await copyTextToClipboard(platformLink);
        await apiPost("/shares", {
          content_type: item.content_type,
          content_id: item.content_id ? String(item.content_id) : null,
          target_type: "copy_link",
          note: note.trim() || null,
          payload,
        });
        notify?.("Share link copied to clipboard!");
        onShared?.({ target_type: "copy_link" });
        onClose?.();
        return;
      }

      const body = {
        content_type: item.content_type,
        content_id: item.content_id ? String(item.content_id) : null,
        target_type: targetType,
        note: note.trim() || null,
        payload,
      };
      if (targetType === "friend") {
        if (selectedFriends.size === 0) throw new Error("Select at least one friend.");
        body.recipient_user_ids = Array.from(selectedFriends);
      } else if (targetType === "conversation") {
        if (!selectedConvId) throw new Error("Select a conversation.");
        body.conversation_id = Number(selectedConvId);
      } else if (targetType === "group" || targetType === "group_discussion") {
        if (!selectedGroupId) throw new Error("Select a research group.");
        body.group_id = Number(selectedGroupId);
      }

      const res = await apiPost("/shares", body);
      notify?.("Shared cleanly with your research network!");
      onShared?.(res);
      onClose?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && onClose?.()}>
      <div className="modal-panel" style={{ maxWidth: 540 }}>
        <div className="modal-head">
          <div>
            <h2 style={{ margin: 0, fontSize: 18 }}>Share Research Content</h2>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 4 }}>
              Send papers, discussions, profiles, or links to friends, DMs, or research groups.
            </p>
          </div>
          <button type="button" className="btn-ghost" onClick={onClose} aria-label="Close share modal">
            ✕
          </button>
        </div>

        <div className="card" style={{ background: "var(--surface-2)", padding: 12, marginBottom: 14 }}>
          <div style={{ display: "flex", gap: 6, marginBottom: 4 }}>
            <span className="tag-pill" style={{ fontSize: 11 }}>{item.content_type}</span>
            {item.source && <span className="tag-pill" style={{ fontSize: 11 }}>{item.source}</span>}
            {item.visibility === "private" && (
              <span className="tag-pill" style={{ fontSize: 11, color: "var(--danger)" }}>🔒 Private</span>
            )}
          </div>
          <div style={{ fontWeight: 700, fontSize: 14 }}>{item.title}</div>
          {item.subtitle && (
            <div className="page-sub" style={{ fontSize: 12, marginTop: 3 }}>{item.subtitle}</div>
          )}
        </div>

        {isPrivatePdf && (
          <div className="alert alert-error" style={{ marginBottom: 12 }}>
            Private uploaded PDFs cannot be shared via messages or groups. Change visibility or grant document access inside Library first.
          </div>
        )}

        <div className="tabs-row" style={{ marginBottom: 12 }}>
          {[
            { id: "friend", label: "Friends" },
            { id: "conversation", label: "Conversation" },
            { id: "group", label: "Research Group" },
            { id: "copy_link", label: "Copy Link" },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              className={`tab-chip ${targetType === t.id ? "active" : ""}`}
              onClick={() => setTargetType(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit}>
          {loading ? (
            <p className="page-sub">Loading your friends &amp; groups...</p>
          ) : targetType === "friend" ? (
            <div>
              <label className="field-label">Select Friends ({selectedFriends.size} selected)</label>
              {friends.length === 0 ? (
                <p className="page-sub" style={{ fontSize: 12.5 }}>
                  No mutual friends yet — accept or send friend requests in Friends Zone, or pick a Conversation / Group above.
                </p>
              ) : (
                <div style={{ maxHeight: 190, overflowY: "auto", display: "flex", flexDirection: "column", gap: 6 }}>
                  {friends.map((fr) => {
                    const checked = selectedFriends.has(fr.user_id);
                    return (
                      <label
                        key={fr.user_id}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 10,
                          padding: "8px 10px",
                          borderRadius: 10,
                          background: checked ? "var(--accent-bg)" : "var(--surface-2)",
                          border: checked ? "1px solid var(--gold)" : "1px solid var(--border)",
                          cursor: "pointer",
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleFriend(fr.user_id)}
                        />
                        <div style={{ flex: 1 }}>
                          <div style={{ fontWeight: 600, fontSize: 13 }}>{fr.full_name}</div>
                          <div className="page-sub" style={{ fontSize: 11.5 }}>{fr.department} · {fr.role}</div>
                        </div>
                      </label>
                    );
                  })}
                </div>
              )}
            </div>
          ) : targetType === "conversation" ? (
            <div>
              <label className="field-label">Select Active Conversation</label>
              <select
                className="select"
                value={selectedConvId}
                onChange={(e) => setSelectedConvId(e.target.value)}
              >
                {conversations.length === 0 && <option value="">No conversations yet</option>}
                {conversations.map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.peer?.full_name} ({c.peer?.department})
                  </option>
                ))}
              </select>
            </div>
          ) : targetType === "group" ? (
            <div>
              <label className="field-label">Select Group Channel</label>
              <select
                className="select"
                value={selectedGroupId}
                onChange={(e) => setSelectedGroupId(e.target.value)}
              >
                {groups.length === 0 && <option value="">Join or create a group first</option>}
                {groups.map((g) => (
                  <option key={g.id} value={String(g.id)}>
                    {g.name} ({g.visibility})
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <div>
              <label className="field-label">Platform Link</label>
              <input className="input" readOnly value={platformLink} />
            </div>
          )}

          <label className="field-label">Optional Note</label>
          <textarea
            className="textarea"
            rows={2}
            maxLength={500}
            placeholder="Add context or why this paper/thread is relevant..."
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />

          {error && <div className="alert alert-error">{error}</div>}

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
            <button type="button" className="btn-ghost" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn-primary" disabled={busy || isPrivatePdf}>
              {busy ? "Sharing..." : targetType === "copy_link" ? "Copy & Log Share" : "Share Now"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
