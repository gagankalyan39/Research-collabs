import React, { useEffect, useState } from "react";
import { apiGet, formatRelativeDate } from "../api";

export function HomeView({
  user,
  commonsStats,
  unreadNotifications,
  unreadMessages,
  onNavigate,
  onOpenProfile,
  onOpenPaper,
  notify,
}) {
  const [recentShares, setRecentShares] = useState([]);
  const [requests, setRequests] = useState({ incoming: [] });
  const [quickQuery, setQuickQuery] = useState("");

  useEffect(() => {
    apiGet("/shares/received?limit=6").then((r) => setRecentShares(Array.isArray(r) ? r : [])).catch(() => {});
    apiGet("/friends/requests").then((r) => setRequests(r || { incoming: [] })).catch(() => {});
  }, []);

  return (
    <div className="page-container">
      <div className="card home-welcome-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: 16 }}>
          <div style={{ maxWidth: 680 }}>
            <div className="tag-pill" style={{ marginBottom: 10, borderColor: "rgba(226,179,59,0.35)", color: "var(--gold)" }}>
              Research Commons for XYZ University
            </div>
            <h1 style={{ margin: "0 0 6px", fontSize: 26, letterSpacing: "-0.02em" }}>Welcome back, {user?.full_name}</h1>
            <p className="page-sub" style={{ margin: 0, lineHeight: 1.55 }}>
              {user?.department || "CSE"} · <span style={{ textTransform: "capitalize" }}>{user?.role || "student"}</span> · Search federated papers, read personalized discussions, and collaborate with your research labs.
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button type="button" className="btn-primary" onClick={() => onNavigate?.("feed")}>
              Open Research Feed
            </button>
            <button type="button" className="btn-secondary" onClick={() => onNavigate?.("assistant")}>
              Ask AI Assistant
            </button>
            <button type="button" className="btn-ghost" onClick={() => onOpenProfile?.("me")}>
              My Profile
            </button>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (quickQuery.trim()) notify?.("Opening Unified Academic Search...");
            onNavigate?.("search");
          }}
          style={{ display: "flex", gap: 10, marginTop: 18 }}
        >
          <input
            className="input"
            placeholder="Quick search topics, papers (OpenAlex / arXiv / Semantic Scholar), or researchers..."
            value={quickQuery}
            onChange={(e) => setQuickQuery(e.target.value)}
          />
          <button type="submit" className="btn-primary" style={{ whiteSpace: "nowrap" }}>Search</button>
        </form>
      </div>

      {/* Quick Workspace Metrics & Jumps */}
      <div className="home-stat-grid">
        <button type="button" className="card home-stat-card" onClick={() => onNavigate?.("library")}>
          <div className="home-stat-label">XYZ University Library</div>
          <div className="home-stat-value gold">{Number(commonsStats?.papers || 0).toLocaleString()}</div>
          <div className="home-stat-sub">Indexed papers · {unreadNotifications || 0} unread alerts →</div>
        </button>
        <button type="button" className="card home-stat-card" onClick={() => onNavigate?.("feed")}>
          <div className="home-stat-label">Campus Discussions</div>
          <div className="home-stat-value">{Number(commonsStats?.posts || 0).toLocaleString()}</div>
          <div className="home-stat-sub">Personalized research feed →</div>
        </button>
        <button type="button" className="card home-stat-card" onClick={() => onNavigate?.("messages")}>
          <div className="home-stat-label">Private Messages</div>
          <div className="home-stat-value">{unreadMessages || 0}</div>
          <div className="home-stat-sub">Unread conversations →</div>
        </button>
        <button type="button" className="card home-stat-card" onClick={() => onNavigate?.("friends")}>
          <div className="home-stat-label">Friends Zone</div>
          <div className="home-stat-value">{(requests.incoming || []).length}</div>
          <div className="home-stat-sub">Incoming friend requests →</div>
        </button>
      </div>

      {/* Recent Shared Research With You */}
      <div className="card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: "0 0 2px" }}>Shared With You Recently</h3>
            <p className="page-sub" style={{ fontSize: 12.5 }}>Direct paper, post, and researcher shares from peers</p>
          </div>
          <button type="button" className="btn-secondary" style={{ fontSize: 12.5 }} onClick={() => onNavigate?.("messages")}>
            Open Messages →
          </button>
        </div>
        {recentShares.length === 0 ? (
          <div style={{ padding: "18px 14px", borderRadius: 10, background: "rgba(255,255,255,0.02)", border: "1px dashed var(--border)" }}>
            <p className="page-sub" style={{ margin: 0 }}>
              Papers, posts, or profiles shared directly with you by colleagues will appear here.
            </p>
          </div>
        ) : (
          <div style={{ display: "grid", gap: 10 }}>
            {recentShares.map((sh) => (
              <div key={sh.id} className="card" style={{ background: "var(--surface-2)", padding: 14 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                  <span><strong>{sh.peer_name}</strong> shared a {sh.content_type?.replace("_", " ")}</span>
                  <span className="page-sub">{formatRelativeDate(sh.created_at)}</span>
                </div>
                <div style={{ fontWeight: 700, marginTop: 4 }}>{sh.payload?.title || "Shared item"}</div>
                {sh.note && <p className="page-sub" style={{ fontSize: 12.5, margin: "4px 0 0" }}>“{sh.note}”</p>}
                {sh.payload?.paper_id && (
                  <button type="button" className="btn-secondary" style={{ fontSize: 12, marginTop: 8 }} onClick={() => onOpenPaper?.(sh.payload.paper_id)}>
                    Open Paper ↗
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
