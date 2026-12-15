import React, { useEffect, useRef, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut, formatBytes, formatRelativeDate, getAuthToken } from "../api";

export function GroupsView({
  user,
  initialGroupId,
  onClearInitialGroup,
  onOpenProfile,
  onOpenPaper,
  onOpenPost,
  onShareItem,
  notify,
}) {
  const [subTab, setSubTab] = useState("discover"); // discover | mine | invites
  const [groups, setGroups] = useState([]);
  const [invitations, setInvitations] = useState([]);
  const [searchQ, setSearchQ] = useState("");
  const [loading, setLoading] = useState(true);

  const [activeGroupId, setActiveGroupId] = useState(null);
  const [groupDetail, setGroupDetail] = useState(null);
  const [messages, setMessages] = useState([]);
  const [groupSubView, setGroupSubView] = useState("chat"); // chat | members | settings

  const [msgText, setMsgText] = useState("");
  const [attFile, setAttFile] = useState(null);
  const [sending, setSending] = useState(false);

  // Create group modal
  const [createOpen, setCreateOpen] = useState(false);
  const [gName, setGName] = useState("");
  const [gDesc, setGDesc] = useState("");
  const [gTopics, setGTopics] = useState("");
  const [gDept, setGDept] = useState(user?.department || "CSE");
  const [gVis, setGVis] = useState("public");
  const [creating, setCreating] = useState(false);

  // Invite researcher modal/select
  const [inviteList, setInviteList] = useState([]);
  const [inviteUid, setInviteUid] = useState("");

  // Edit group fields (owner/admin)
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editVis, setEditVis] = useState("public");
  const [transferUid, setTransferUid] = useState("");

  const activeGroupRef = useRef(null);
  activeGroupRef.current = activeGroupId;
  const bottomRef = useRef(null);

  const loadGroups = async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (subTab === "mine") qs.set("mine", "true");
      if (searchQ.trim()) qs.set("q", searchQ.trim());
      const res = await apiGet(`/groups?${qs.toString()}`);
      setGroups(Array.isArray(res?.groups) ? res.groups : []);
      setInvitations(Array.isArray(res?.invitations) ? res.invitations : []);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setLoading(false);
    }
  };

  const loadGroupDetailAndMessages = async (gid) => {
    if (!gid) {
      setGroupDetail(null);
      setMessages([]);
      return;
    }
    try {
      const d = await apiGet(`/groups/${gid}`);
      setGroupDetail(d);
      setEditName(d.name || "");
      setEditDesc(d.description || "");
      setEditVis(d.visibility || "public");
      if (d.is_member) {
        const msgs = await apiGet(`/groups/${gid}/messages`);
        setMessages(Array.isArray(msgs) ? msgs : []);
        setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
      } else {
        setMessages([]);
      }
      if (d.my_role === "owner" || d.my_role === "admin") {
        apiGet("/researchers?limit=60")
          .then((rows) => setInviteList((Array.isArray(rows) ? rows : []).filter((r) => r.user_id && r.user_id !== user?.user_id)))
          .catch(() => {});
      }
    } catch (err) {
      notify?.(err.message);
    }
  };

  useEffect(() => {
    loadGroups();
  }, [subTab]);

  useEffect(() => {
    if (initialGroupId) {
      setActiveGroupId(Number(initialGroupId));
      onClearInitialGroup?.();
    }
  }, [initialGroupId]);

  useEffect(() => {
    if (activeGroupId) {
      loadGroupDetailAndMessages(activeGroupId);
    }
  }, [activeGroupId]);

  useEffect(() => {
    const onWs = (ev) => {
      const d = ev.detail;
      if (d?.type === "group_message" && Number(d.group_id) === Number(activeGroupRef.current)) {
        setMessages((prev) => {
          if (prev.some((m) => m.id === d.message?.id)) return prev;
          return [...prev, d.message];
        });
        setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
      }
    };
    window.addEventListener("crc:ws_event", onWs);
    const timer = setInterval(() => {
      if (activeGroupRef.current && groupDetail?.is_member) {
        apiGet(`/groups/${activeGroupRef.current}/messages`)
          .then((msgs) => Array.isArray(msgs) && setMessages(msgs))
          .catch(() => {});
      }
    }, 10000);
    return () => {
      window.removeEventListener("crc:ws_event", onWs);
      clearInterval(timer);
    };
  }, [groupDetail?.is_member]);

  const handleCreateGroup = async (e) => {
    e.preventDefault();
    if (!gName.trim() || creating) return;
    setCreating(true);
    try {
      const created = await apiPost("/groups", {
        name: gName.trim(),
        description: gDesc.trim(),
        topics: gTopics.split(",").map((x) => x.trim()).filter(Boolean),
        department: gDept || null,
        visibility: gVis,
      });
      setCreateOpen(false);
      setGName("");
      setGDesc("");
      setGTopics("");
      notify?.(`Created research group "${created.name}"!`);
      setActiveGroupId(created.id);
      loadGroups();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleJoinGroup = async (gid) => {
    try {
      const res = await apiPost(`/groups/${gid}/join`, {});
      notify?.(res.status === "requested" ? "Join request submitted to group admins!" : "Joined research group!");
      loadGroups();
      if (activeGroupId === gid) loadGroupDetailAndMessages(gid);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleRespondInvitation = async (inv, accept) => {
    try {
      await apiPost(`/groups/${inv.group_id}/invitations/${inv.id}/${accept ? "accept" : "decline"}`, {});
      notify?.(accept ? `Joined ${inv.group_name}!` : "Invitation declined.");
      loadGroups();
      if (accept) setActiveGroupId(inv.group_id);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleSendMessage = async (e) => {
    e.preventDefault();
    if (!activeGroupId || sending || (!msgText.trim() && !attFile)) return;
    setSending(true);
    const clientMsgId = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `gm_${Date.now()}`;
    try {
      let sent;
      if (attFile) {
        const fd = new FormData();
        fd.append("file", attFile);
        fd.append("body", msgText.trim());
        fd.append("client_msg_id", clientMsgId);
        sent = await apiPost(`/groups/${activeGroupId}/attachments`, fd);
      } else {
        sent = await apiPost(`/groups/${activeGroupId}/messages`, {
          body: msgText.trim(),
          content_type: "text",
          client_msg_id: clientMsgId,
        });
      }
      setMsgText("");
      setAttFile(null);
      setMessages((prev) => (prev.some((m) => m.id === sent.id) ? prev : [...prev, sent]));
      setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSending(false);
    }
  };

  const handleCoverUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file || !activeGroupId) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const updated = await apiPost(`/groups/${activeGroupId}/image`, fd);
      setGroupDetail(updated);
      notify?.("Group cover image updated!");
      loadGroups();
    } catch (err) {
      notify?.(err.message);
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Research Groups &amp; Lab Channels</h1>
          <p className="page-sub">
            Collaborate in public or private research groups, share papers, and coordinate with lab colleagues.
          </p>
        </div>
        <button type="button" className="btn-primary" onClick={() => setCreateOpen(true)}>
          + Create Group
        </button>
      </div>

      {!activeGroupId ? (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
            <div className="tabs-row" style={{ marginBottom: 0 }}>
              {[
                { id: "discover", label: "All Groups" },
                { id: "mine", label: "My Groups" },
                { id: "invites", label: `Invitations (${invitations.length})` },
              ].map((t) => (
                <button key={t.id} type="button" className={`tab-chip ${subTab === t.id ? "active" : ""}`} onClick={() => setSubTab(t.id)}>
                  {t.label}
                </button>
              ))}
            </div>
            <form
              style={{ display: "flex", gap: 8 }}
              onSubmit={(e) => {
                e.preventDefault();
                loadGroups();
              }}
            >
              <input className="input" style={{ width: 220 }} placeholder="Search groups or topics..." value={searchQ} onChange={(e) => setSearchQ(e.target.value)} />
              <button type="submit" className="btn-secondary">Search</button>
            </form>
          </div>

          {subTab === "invites" ? (
            invitations.length === 0 ? (
              <div className="card"><p className="page-sub">No pending group invitations.</p></div>
            ) : (
              <div style={{ display: "grid", gap: 10 }}>
                {invitations.map((inv) => (
                  <div key={inv.id} className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                    <div>
                      <div style={{ fontWeight: 700 }}>{inv.group_name} ({inv.visibility})</div>
                      <div className="page-sub" style={{ fontSize: 12.5 }}>Invited by {inv.inviter_name}</div>
                    </div>
                    <div style={{ display: "flex", gap: 8 }}>
                      <button type="button" className="btn-primary" onClick={() => handleRespondInvitation(inv, true)}>Accept &amp; Join</button>
                      <button type="button" className="btn-ghost" onClick={() => handleRespondInvitation(inv, false)}>Decline</button>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : loading ? (
            <div className="card"><p className="page-sub">Loading groups...</p></div>
          ) : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 16 }}>
              {groups.map((g) => (
                <div key={g.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {g.cover_image_url && (
                    <img src={g.cover_image_url} alt={g.name} style={{ width: "100%", height: 110, objectFit: "cover", borderRadius: 10 }} />
                  )}
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                    <div>
                      <button type="button" className="post-title" style={{ margin: 0, fontSize: 16 }} onClick={() => setActiveGroupId(g.id)}>
                        {g.name}
                      </button>
                      <div className="page-sub" style={{ fontSize: 12 }}>
                        {g.visibility === "private" ? "🔒 Private" : "🌐 Public"} · {g.member_count || 0} members
                        {g.department ? ` · ${g.department}` : ""}
                      </div>
                    </div>
                    {g.unread_count > 0 && <span className="notif-badge">{g.unread_count}</span>}
                  </div>
                  <p className="page-sub" style={{ fontSize: 12.5, margin: 0 }}>{g.description || "Collaborative research group."}</p>
                  <div className="tag-row" style={{ marginBottom: 0 }}>
                    {(g.topics || []).slice(0, 4).map((t, i) => (
                      <span key={i} className="tag-pill" style={{ fontSize: 11 }}>{t}</span>
                    ))}
                  </div>
                  <div style={{ display: "flex", gap: 8, marginTop: "auto" }}>
                    {g.is_member ? (
                      <button type="button" className="btn-primary" style={{ flex: 1, fontSize: 12.5 }} onClick={() => setActiveGroupId(g.id)}>
                        Open Group Chat →
                      </button>
                    ) : g.has_pending_request ? (
                      <button type="button" className="btn-secondary" disabled style={{ flex: 1, fontSize: 12.5 }}>
                        Request Pending
                      </button>
                    ) : (
                      <button type="button" className="btn-primary" style={{ flex: 1, fontSize: 12.5 }} onClick={() => handleJoinGroup(g.id)}>
                        {g.visibility === "private" ? "Request to Join" : "Join Group"}
                      </button>
                    )}
                  </div>
                </div>
              ))}
              {groups.length === 0 && (
                <div className="card"><p className="page-sub">No research groups found matching your criteria.</p></div>
              )}
            </div>
          )}
        </>
      ) : (
        /* Active Group Detail & Chat */
        <div style={{ display: "grid", gap: 14 }}>
          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
                <button type="button" className="btn-ghost" onClick={() => { setActiveGroupId(null); setGroupDetail(null); loadGroups(); }}>
                  ← All Groups
                </button>
                {groupDetail?.cover_image_url && (
                  <img src={groupDetail.cover_image_url} alt={groupDetail.name} style={{ width: 44, height: 44, objectFit: "cover", borderRadius: 10 }} />
                )}
                <div>
                  <h2 style={{ margin: 0, fontSize: 19 }}>{groupDetail?.name}</h2>
                  <div className="page-sub" style={{ fontSize: 12 }}>
                    {groupDetail?.visibility === "private" ? "🔒 Private" : "🌐 Public"} · {groupDetail?.member_count || 0} members
                    {groupDetail?.my_role ? ` · Role: ${groupDetail.my_role}` : ""}
                  </div>
                </div>
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                {!groupDetail?.is_member ? (
                  <button type="button" className="btn-primary" onClick={() => handleJoinGroup(activeGroupId)}>
                    {groupDetail?.visibility === "private" ? "Request to Join" : "Join Group"}
                  </button>
                ) : (
                  <>
                    <button type="button" className={`tab-chip ${groupSubView === "chat" ? "active" : ""}`} onClick={() => setGroupSubView("chat")}>Chat</button>
                    <button type="button" className={`tab-chip ${groupSubView === "members" ? "active" : ""}`} onClick={() => setGroupSubView("members")}>Members ({groupDetail?.member_count || 0})</button>
                    {(groupDetail?.my_role === "owner" || groupDetail?.my_role === "admin") && (
                      <button type="button" className={`tab-chip ${groupSubView === "settings" ? "active" : ""}`} onClick={() => setGroupSubView("settings")}>Settings</button>
                    )}
                    {groupDetail?.my_role !== "owner" && (
                      <button
                        type="button"
                        className="btn-ghost"
                        style={{ color: "var(--danger)", fontSize: 12 }}
                        onClick={async () => {
                          await apiPost(`/groups/${activeGroupId}/leave`, {});
                          notify?.("Left the group.");
                          setActiveGroupId(null);
                          loadGroups();
                        }}
                      >
                        Leave Group
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>
          </div>

          {!groupDetail?.is_member ? (
            <div className="card">
              <p className="page-sub">Join this group to participate in group chat and shared papers.</p>
            </div>
          ) : groupSubView === "chat" ? (
            <div className="card" style={{ display: "flex", flexDirection: "column", height: 480 }}>
              <div style={{ flex: 1, overflowY: "auto", display: "flex", flexDirection: "column", gap: 10, paddingRight: 6 }}>
                {messages.map((m) => (
                  <div key={m.id} className="card" style={{ background: "var(--surface-2)", padding: 11 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                      <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(m.sender_user_id)}>
                        {m.sender_name} ({m.sender_department || "CU"})
                      </button>
                      <span className="page-sub">{formatRelativeDate(m.created_at)}</span>
                    </div>
                    <div style={{ marginTop: 4, fontSize: 13.5, whiteSpace: "pre-wrap" }}>{m.body}</div>
                    {m.content_type !== "text" && m.shared_payload?.title && (
                      <div style={{ marginTop: 6, padding: "7px 10px", background: "var(--bg)", borderRadius: 8 }}>
                        <span className="tag-pill" style={{ fontSize: 10.5 }}>{m.content_type}</span>{" "}
                        <strong>{m.shared_payload.title}</strong>
                        {m.shared_payload.paper_id && (
                          <button type="button" className="btn-ghost" style={{ fontSize: 11.5, marginLeft: 8 }} onClick={() => onOpenPaper?.(m.shared_payload.paper_id)}>
                            Open Paper ↗
                          </button>
                        )}
                        {m.shared_payload.post_id && (
                          <button type="button" className="btn-ghost" style={{ fontSize: 11.5, marginLeft: 8 }} onClick={() => onOpenPost?.(m.shared_payload.post_id)}>
                            Open Post ↗
                          </button>
                        )}
                      </div>
                    )}
                    {(m.attachments || []).map((att) => (
                      <div key={att.id} style={{ marginTop: 6 }}>
                        <a href={`${att.url}?token=${encodeURIComponent(getAuthToken())}`} target="_blank" rel="noopener noreferrer" className="paper-attach-pill">
                          📎 {att.file_name} ({formatBytes(att.size_bytes)})
                        </a>
                      </div>
                    ))}
                  </div>
                ))}
                {messages.length === 0 && <p className="page-sub">No messages in this group channel yet. Start the discussion!</p>}
                <div ref={bottomRef} />
              </div>

              <form onSubmit={handleSendMessage} style={{ display: "flex", gap: 8, paddingTop: 10, borderTop: "1px solid var(--border)", alignItems: "center" }}>
                <label className="btn-secondary" style={{ fontSize: 12, padding: "8px 10px", cursor: "pointer" }}>
                  📎 {attFile ? attFile.name.slice(0, 14) : "Attach"}
                  <input type="file" style={{ display: "none" }} accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.md,.csv,.json" onChange={(e) => setAttFile(e.target.files?.[0] || null)} />
                </label>
                <input
                  className="input"
                  style={{ flex: 1 }}
                  placeholder="Message the group (use @name to mention)..."
                  value={msgText}
                  onChange={(e) => setMsgText(e.target.value)}
                />
                <button type="submit" className="btn-primary" disabled={sending || (!msgText.trim() && !attFile)}>
                  {sending ? "Sending..." : "Send"}
                </button>
              </form>
            </div>
          ) : groupSubView === "members" ? (
            <div style={{ display: "grid", gap: 14 }}>
              {(groupDetail.my_role === "owner" || groupDetail.my_role === "admin") && (
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Invite Researcher</h3>
                  <div style={{ display: "flex", gap: 8 }}>
                    <select className="select" style={{ flex: 1 }} value={inviteUid} onChange={(e) => setInviteUid(e.target.value)}>
                      <option value="">Choose researcher...</option>
                      {inviteList.map((r) => (
                        <option key={r.user_id} value={r.user_id}>{r.name} ({r.department})</option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={!inviteUid}
                      onClick={async () => {
                        try {
                          await apiPost(`/groups/${activeGroupId}/invite`, { user_id: inviteUid });
                          notify?.("Invitation sent!");
                          setInviteUid("");
                        } catch (err) {
                          notify?.(err.message);
                        }
                      }}
                    >
                      Send Invite
                    </button>
                  </div>

                  {(groupDetail.join_requests || []).length > 0 && (
                    <div style={{ marginTop: 14 }}>
                      <h4>Pending Join Requests</h4>
                      {groupDetail.join_requests.map((jr) => (
                        <div key={jr.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
                          <span>{jr.user?.full_name} ({jr.user?.department})</span>
                          <div style={{ display: "flex", gap: 6 }}>
                            <button type="button" className="btn-primary" style={{ fontSize: 12 }} onClick={async () => { await apiPost(`/groups/${activeGroupId}/requests/${jr.id}/approve`, {}); notify?.("Approved!"); loadGroupDetailAndMessages(activeGroupId); }}>Approve</button>
                            <button type="button" className="btn-ghost" style={{ fontSize: 12 }} onClick={async () => { await apiPost(`/groups/${activeGroupId}/requests/${jr.id}/reject`, {}); notify?.("Rejected."); loadGroupDetailAndMessages(activeGroupId); }}>Reject</button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              <div className="card">
                <h3 style={{ marginTop: 0 }}>Group Members</h3>
                {(groupDetail.members || []).map((m) => (
                  <div key={m.user_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
                    <div>
                      <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(m.user_id)}>{m.full_name}</button>
                      <span className="tag-pill" style={{ fontSize: 11, marginLeft: 8 }}>{m.group_role}</span>
                      <span className="page-sub" style={{ fontSize: 12, marginLeft: 8 }}>{m.department}</span>
                    </div>
                    {(groupDetail.my_role === "owner" || (groupDetail.my_role === "admin" && m.group_role === "member")) && m.group_role !== "owner" && (
                      <button
                        type="button"
                        className="btn-ghost"
                        style={{ fontSize: 12, color: "var(--danger)" }}
                        onClick={async () => {
                          await apiDelete(`/groups/${activeGroupId}/members/${m.user_id}`);
                          notify?.("Removed member.");
                          loadGroupDetailAndMessages(activeGroupId);
                        }}
                      >
                        Remove
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Group Settings &amp; Cover Image</h3>
              <label className="field-label">Upload Cover Image</label>
              <input type="file" accept=".png,.jpg,.jpeg,.webp" onChange={handleCoverUpload} />
              <div className="form-grid-2" style={{ marginTop: 10 }}>
                <div>
                  <label className="field-label">Group Name</label>
                  <input className="input" value={editName} onChange={(e) => setEditName(e.target.value)} />
                </div>
                <div>
                  <label className="field-label">Visibility</label>
                  <select className="select" value={editVis} onChange={(e) => setEditVis(e.target.value)}>
                    <option value="public">Public</option>
                    <option value="private">Private</option>
                  </select>
                </div>
              </div>
              <label className="field-label">Description</label>
              <textarea className="textarea" rows={2} value={editDesc} onChange={(e) => setEditDesc(e.target.value)} />
              <button
                type="button"
                className="btn-primary"
                style={{ marginTop: 12 }}
                onClick={async () => {
                  await apiPut(`/groups/${activeGroupId}`, { name: editName, description: editDesc, visibility: editVis });
                  notify?.("Group updated!");
                  loadGroupDetailAndMessages(activeGroupId);
                }}
              >
                Save Group Settings
              </button>

              {groupDetail?.my_role === "owner" && (
                <div style={{ marginTop: 22, paddingTop: 14, borderTop: "1px solid var(--border)" }}>
                  <h4>Owner Actions</h4>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    <select className="select" style={{ width: 220 }} value={transferUid} onChange={(e) => setTransferUid(e.target.value)}>
                      <option value="">Transfer ownership to...</option>
                      {(groupDetail.members || []).filter((m) => m.user_id !== user?.user_id).map((m) => (
                        <option key={m.user_id} value={m.user_id}>{m.full_name}</option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={!transferUid}
                      onClick={async () => {
                        await apiPost(`/groups/${activeGroupId}/transfer`, { new_owner_user_id: transferUid });
                        notify?.("Ownership transferred.");
                        loadGroupDetailAndMessages(activeGroupId);
                      }}
                    >
                      Transfer Ownership
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      style={{ color: "var(--danger)", marginLeft: "auto" }}
                      onClick={async () => {
                        await apiDelete(`/groups/${activeGroupId}`);
                        notify?.("Group deleted.");
                        setActiveGroupId(null);
                        loadGroups();
                      }}
                    >
                      Delete Group
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {createOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setCreateOpen(false)}>
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-head">
              <h2 style={{ margin: 0, fontSize: 18 }}>Create Research Group</h2>
              <button type="button" className="btn-ghost" onClick={() => setCreateOpen(false)}>✕</button>
            </div>
            <form onSubmit={handleCreateGroup}>
              <label className="field-label">Group Name</label>
              <input className="input" required minLength={2} value={gName} onChange={(e) => setGName(e.target.value)} placeholder="e.g., Agentic RAG Reading Group" />
              <label className="field-label">Description</label>
              <textarea className="textarea" rows={2} value={gDesc} onChange={(e) => setGDesc(e.target.value)} placeholder="Weekly paper readings and codebase experiments..." />
              <div className="form-grid-2">
                <div>
                  <label className="field-label">Department</label>
                  <input className="input" value={gDept} onChange={(e) => setGDept(e.target.value)} />
                </div>
                <div>
                  <label className="field-label">Visibility</label>
                  <select className="select" value={gVis} onChange={(e) => setGVis(e.target.value)}>
                    <option value="public">Public (Anyone can join)</option>
                    <option value="private">Private (Approval / Invite)</option>
                  </select>
                </div>
              </div>
              <label className="field-label">Research Topics (comma separated)</label>
              <input className="input" value={gTopics} onChange={(e) => setGTopics(e.target.value)} placeholder="rag, agents, robotics" />
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
                <button type="button" className="btn-ghost" onClick={() => setCreateOpen(false)}>Cancel</button>
                <button type="submit" className="btn-primary" disabled={creating}>{creating ? "Creating..." : "Create Group"}</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
