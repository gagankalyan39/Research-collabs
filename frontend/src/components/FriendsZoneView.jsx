import React, { useEffect, useMemo, useState } from "react";
import { apiDelete, apiGet, apiPost } from "../api";

const EDGE_COLORS = {
  friend: "#34d399",
  mutual_friend: "#38bdf8",
  shared_interest: "#e2b33b",
  same_group: "#a78bfa",
  same_department: "#71717a",
};

export function FriendsZoneView({ user, onOpenProfile, onStartMessage, notify }) {
  const [subTab, setSubTab] = useState("friends"); // friends | requests | suggestions | graph
  const [friends, setFriends] = useState([]);
  const [requests, setRequests] = useState({ incoming: [], outgoing: [] });
  const [suggestions, setSuggestions] = useState([]);
  const [graphData, setGraphData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filterQ, setFilterQ] = useState("");

  // Interactive graph filters & inspected node
  const [showFilters, setShowFilters] = useState({
    friend: true,
    mutual_friend: true,
    shared_interest: true,
    same_group: true,
    same_department: true,
  });
  const [selectedNode, setSelectedNode] = useState(null);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [fr, rq, sg, net] = await Promise.all([
        apiGet("/friends").catch(() => []),
        apiGet("/friends/requests").catch(() => ({ incoming: [], outgoing: [] })),
        apiGet("/friends/suggestions?limit=15").catch(() => []),
        user?.user_id ? apiGet(`/users/${user.user_id}/network`).catch(() => null) : Promise.resolve(null),
      ]);
      setFriends(Array.isArray(fr) ? fr : []);
      setRequests(rq || { incoming: [], outgoing: [] });
      setSuggestions(Array.isArray(sg) ? sg : []);
      setGraphData(net);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, [user?.user_id]);

  const handleAccept = async (reqId) => {
    try {
      await apiPost(`/friends/requests/${reqId}/accept`, {});
      notify?.("Friend request accepted!");
      loadAll();
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleReject = async (reqId) => {
    try {
      await apiPost(`/friends/requests/${reqId}/reject`, {});
      notify?.("Friend request declined.");
      loadAll();
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleCancel = async (reqId) => {
    try {
      await apiDelete(`/friends/requests/${reqId}`);
      notify?.("Friend request cancelled.");
      loadAll();
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleSendRequest = async (uid, name) => {
    try {
      await apiPost(`/friends/requests/${uid}`, { message: "Let's connect on Research Commons for XYZ University!" });
      notify?.(`Friend request sent to ${name}!`);
      loadAll();
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleUnfriend = async (uid, name) => {
    try {
      await apiDelete(`/friends/${uid}`);
      notify?.(`Removed ${name} from friends.`);
      loadAll();
    } catch (err) {
      notify?.(err.message);
    }
  };

  // Compute deterministic radial SVG positions for interactive ego network
  const graphLayout = useMemo(() => {
    if (!graphData?.nodes?.length) return { nodes: [], edges: [] };
    const cx = 360;
    const cy = 220;
    const centerId = graphData.center_user_id;
    const allowedEdgeTypes = new Set(
      Object.entries(showFilters)
        .filter(([, on]) => on)
        .map(([k]) => k)
    );
    const activeEdges = (graphData.edges || []).filter((e) => allowedEdgeTypes.has(e.edge_type));
    const connectedIds = new Set([centerId]);
    for (const e of activeEdges) {
      connectedIds.add(e.source);
      connectedIds.add(e.target);
    }
    const others = graphData.nodes.filter((n) => n.user_id !== centerId && connectedIds.has(n.user_id));
    const positions = { [centerId]: { x: cx, y: cy } };
    others.forEach((n, idx) => {
      const angle = (2 * Math.PI * idx) / Math.max(1, others.length);
      const isDirectFriend = n.relation === "friend" || n.relation === "mutual_friend";
      const radius = isDirectFriend ? 120 : 185;
      positions[n.user_id] = {
        x: Math.round(cx + radius * Math.cos(angle)),
        y: Math.round(cy + radius * Math.sin(angle)),
      };
    });
    const visibleNodes = graphData.nodes
      .filter((n) => positions[n.user_id])
      .map((n) => ({ ...n, ...positions[n.user_id] }));
    return { nodes: visibleNodes, edges: activeEdges, positions };
  }, [graphData, showFilters]);

  const filteredFriends = friends.filter((f) => {
    if (!filterQ.trim()) return true;
    const ql = filterQ.toLowerCase();
    return (
      (f.full_name || "").toLowerCase().includes(ql) ||
      (f.department || "").toLowerCase().includes(ql) ||
      (f.interests || []).some((x) => x.toLowerCase().includes(ql))
    );
  });

  const incomingCount = (requests.incoming || []).length;

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Friends Zone &amp; Research Network</h1>
          <p className="page-sub">
            Connect mutually with colleagues (distinct from 1-way follows), inspect mutual friends, and explore your collaboration graph.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <input
            className="input"
            style={{ width: 220 }}
            placeholder="Filter friends..."
            value={filterQ}
            onChange={(e) => setFilterQ(e.target.value)}
          />
        </div>
      </div>

      <div className="tabs-row">
        {[
          { id: "friends", label: `My Friends (${friends.length})` },
          { id: "requests", label: `Requests (${incomingCount} incoming · ${(requests.outgoing || []).length} sent)` },
          { id: "suggestions", label: `Suggested Peers (${suggestions.length})` },
          { id: "graph", label: `Network Graph (${graphData?.stats?.node_count || 0} nodes)` },
        ].map((t) => (
          <button
            key={t.id}
            type="button"
            className={`tab-chip ${subTab === t.id ? "active" : ""}`}
            onClick={() => setSubTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="card"><p className="page-sub">Loading Friends Zone...</p></div>
      ) : subTab === "friends" ? (
        friends.length === 0 ? (
          <div className="card">
            <p className="page-sub">No mutual friends yet. Check "Suggested Peers" or search Researchers to send friend requests!</p>
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(290px, 1fr))", gap: 14 }}>
            {filteredFriends.map((fr) => (
              <div key={fr.user_id} className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10 }}>
                  <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                    {fr.avatar_url ? (
                      <img src={fr.avatar_url} alt={fr.full_name} className="avatar-circle" style={{ width: 38, height: 38, objectFit: "cover" }} />
                    ) : (
                      <div className="avatar-circle" style={{ width: 38, height: 38 }}>
                        {(fr.full_name || "CU").slice(0, 2).toUpperCase()}
                      </div>
                    )}
                    <div>
                      <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(fr.user_id)}>
                        {fr.full_name}
                      </button>
                      <div className="page-sub" style={{ fontSize: 12 }}>
                        {fr.department} · {fr.role} · {fr.mutual_friends_count || 0} mutual
                      </div>
                    </div>
                  </div>
                </div>
                {fr.bio && <p className="page-sub" style={{ fontSize: 12.5, margin: 0 }}>{fr.bio}</p>}
                <div style={{ display: "flex", gap: 8, marginTop: "auto" }}>
                  <button type="button" className="btn-primary" style={{ fontSize: 12, flex: 1 }} onClick={() => onStartMessage?.(fr.user_id)}>
                    💬 Message
                  </button>
                  <button type="button" className="btn-secondary" style={{ fontSize: 12 }} onClick={() => onOpenProfile?.(fr.user_id)}>
                    Profile
                  </button>
                  <button type="button" className="btn-ghost" style={{ fontSize: 12, color: "var(--danger)" }} onClick={() => handleUnfriend(fr.user_id, fr.full_name)}>
                    Unfriend
                  </button>
                </div>
              </div>
            ))}
          </div>
        )
      ) : subTab === "requests" ? (
        <div className="form-grid-2">
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Incoming Requests ({incomingCount})</h3>
            {incomingCount === 0 ? (
              <p className="page-sub">No pending incoming friend requests.</p>
            ) : (
              requests.incoming.map((req) => (
                <div key={req.id} className="card" style={{ background: "var(--surface-2)", padding: 12, marginBottom: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <div>
                      <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(req.sender_user_id)}>
                        {req.user?.full_name}
                      </button>
                      <div className="page-sub" style={{ fontSize: 12 }}>
                        {req.user?.department} · {req.mutual_friends_count || 0} mutual friends
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: 6 }}>
                      <button type="button" className="btn-primary" style={{ fontSize: 12, padding: "5px 10px" }} onClick={() => handleAccept(req.id)}>
                        Accept
                      </button>
                      <button type="button" className="btn-ghost" style={{ fontSize: 12 }} onClick={() => handleReject(req.id)}>
                        Decline
                      </button>
                    </div>
                  </div>
                  {req.message && <p className="page-sub" style={{ fontSize: 12, margin: "6px 0 0" }}>“{req.message}”</p>}
                </div>
              ))
            )}
          </div>

          <div className="card">
            <h3 style={{ marginTop: 0 }}>Sent Requests ({(requests.outgoing || []).length})</h3>
            {(requests.outgoing || []).length === 0 ? (
              <p className="page-sub">No outgoing pending friend requests.</p>
            ) : (
              requests.outgoing.map((req) => (
                <div key={req.id} className="card" style={{ background: "var(--surface-2)", padding: 12, marginBottom: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <div>
                      <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(req.receiver_user_id)}>
                        {req.user?.full_name}
                      </button>
                      <div className="page-sub" style={{ fontSize: 12 }}>{req.user?.department} · {req.user?.role}</div>
                    </div>
                    <button type="button" className="btn-secondary" style={{ fontSize: 12, padding: "5px 10px" }} onClick={() => handleCancel(req.id)}>
                      Cancel
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      ) : subTab === "suggestions" ? (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 14 }}>
          {suggestions.map((sg) => (
            <div key={sg.user_id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
                <div>
                  <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(sg.user_id)}>
                    {sg.full_name}
                  </button>
                  <div className="page-sub" style={{ fontSize: 12 }}>{sg.department} · {sg.role}</div>
                </div>
                <button type="button" className="btn-primary" style={{ fontSize: 12, padding: "5px 10px" }} onClick={() => handleSendRequest(sg.user_id, sg.full_name)}>
                  + Add Friend
                </button>
              </div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {(sg.reasons || []).map((r, i) => (
                  <span key={i} className="why-pill" style={{ marginBottom: 0 }}>{r}</span>
                ))}
              </div>
              {sg.bio && <p className="page-sub" style={{ fontSize: 12, margin: 0 }}>{sg.bio}</p>}
            </div>
          ))}
          {suggestions.length === 0 && (
            <div className="card"><p className="page-sub">No new researcher suggestions available right now.</p></div>
          )}
        </div>
      ) : (
        <div className="form-grid-2" style={{ gridTemplateColumns: "minmax(0, 1fr) 310px" }}>
          <div className="card">
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12, alignItems: "center" }}>
              {Object.entries(EDGE_COLORS).map(([k, col]) => (
                <label key={k} style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={Boolean(showFilters[k])}
                    onChange={() => setShowFilters((p) => ({ ...p, [k]: !p[k] }))}
                  />
                  <span style={{ width: 10, height: 10, borderRadius: "50%", background: col, display: "inline-block" }} />
                  <span>{k.replace("_", " ")}</span>
                </label>
              ))}
            </div>

            <svg viewBox="0 0 720 440" style={{ width: "100%", height: 420, background: "var(--bg)", borderRadius: 12, border: "1px solid var(--border)" }}>
              {graphLayout.edges.map((e, i) => {
                const p1 = graphLayout.positions[e.source];
                const p2 = graphLayout.positions[e.target];
                if (!p1 || !p2) return null;
                return (
                  <line
                    key={`ed-${i}`}
                    x1={p1.x}
                    y1={p1.y}
                    x2={p2.x}
                    y2={p2.y}
                    stroke={EDGE_COLORS[e.edge_type] || "#52525b"}
                    strokeWidth={e.edge_type === "friend" || e.edge_type === "mutual_friend" ? 2.4 : 1.4}
                    strokeOpacity={0.75}
                  />
                );
              })}

              {graphLayout.nodes.map((n) => {
                const isSelf = n.user_id === graphData?.center_user_id;
                const fill = isSelf ? "#e2b33b" : EDGE_COLORS[n.relation] || "#94a3b8";
                return (
                  <g
                    key={n.user_id}
                    style={{ cursor: "pointer" }}
                    onClick={() => setSelectedNode(n)}
                  >
                    <circle
                      cx={n.x}
                      cy={n.y}
                      r={isSelf ? 20 : 14}
                      fill={fill}
                      stroke={selectedNode?.user_id === n.user_id ? "#ffffff" : "#09090b"}
                      strokeWidth={2}
                    />
                    <text
                      x={n.x}
                      y={n.y + (isSelf ? 34 : 27)}
                      textAnchor="middle"
                      fill="#f4f4f5"
                      fontSize="11"
                      fontWeight={isSelf ? "700" : "500"}
                    >
                      {(n.full_name || "User").split(" ").slice(0, 2).join(" ")}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          <div className="card">
            <h3 style={{ marginTop: 0 }}>Node Inspector</h3>
            {!selectedNode ? (
              <p className="page-sub" style={{ fontSize: 13 }}>
                Click any researcher node in the graph to inspect your connection path, department, interests, and quick actions.
              </p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ fontWeight: 700, fontSize: 16 }}>{selectedNode.full_name}</div>
                <div className="page-sub" style={{ fontSize: 12.5 }}>
                  {selectedNode.department} · {selectedNode.role} · Relation: <strong>{selectedNode.relation}</strong>
                </div>
                <div className="tag-row">
                  {(selectedNode.interests || []).slice(0, 5).map((t, i) => (
                    <span key={i} className="tag-pill" style={{ fontSize: 11 }}>{t}</span>
                  ))}
                </div>
                {selectedNode.user_id !== user?.user_id && (
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <button type="button" className="btn-primary" style={{ fontSize: 12 }} onClick={() => onOpenProfile?.(selectedNode.user_id)}>
                      View Profile
                    </button>
                    <button type="button" className="btn-secondary" style={{ fontSize: 12 }} onClick={() => onStartMessage?.(selectedNode.user_id)}>
                      💬 Message
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
