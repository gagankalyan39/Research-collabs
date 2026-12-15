import React, { useEffect, useMemo, useState } from "react";
import { apiGet } from "../../api";
import { InteractiveNetworkGraph } from "./AdminCharts";

export function CollaborationNetworkPage({ filters, notify }) {
  const [collabType, setCollabType] = useState("all");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState(null);

  useEffect(() => {
    setLoading(true);
    const qs = new URLSearchParams({ collaboration_type: collabType });
    if (filters.department) qs.set("department", filters.department);
    if (filters.topic) qs.set("topic", filters.topic);
    if (filters.dateRange) qs.set("date_range", filters.dateRange);
    if (filters.dateFrom) qs.set("date_from", filters.dateFrom);
    if (filters.dateTo) qs.set("date_to", filters.dateTo);
    apiGet(`/analytics/network?${qs.toString()}`)
      .then((res) => {
        setData(res);
        setSelectedNodeId(null);
      })
      .catch((e) => notify?.(e.message))
      .finally(() => setLoading(false));
  }, [collabType, filters.department, filters.topic, filters.dateRange, filters.dateFrom, filters.dateTo, filters.refreshKey]);

  const nodes = data?.nodes || [];
  const edges = data?.edges || [];
  const summary = data?.summary || {};
  const counts = data?.counts_by_type || {};

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedNodeId) || null,
    [nodes, selectedNodeId]
  );

  const selectedEdges = useMemo(() => {
    if (!selectedNodeId) return [];
    return edges.filter((e) => e.source === selectedNodeId || e.target === selectedNodeId);
  }, [edges, selectedNodeId]);

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-kpi-grid">
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">Active Researchers in Graph</span>
          <span className="admin-kpi-val gold">{summary.total_nodes ?? 0}</span>
          <span className="admin-kpi-sub">{summary.total_edges ?? 0} total connections</span>
        </div>
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">Real Research Collaborations</span>
          <span className="admin-kpi-val" style={{ color: "var(--teal)" }}>
            {summary.real_collaboration_edges ?? 0}
          </span>
          <span className="admin-kpi-sub">Shared pubs · Shared docs · Discussions · Co-saves</span>
        </div>
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">Social Ties (Strictly Separated)</span>
          <span className="admin-kpi-val">{summary.social_edges ?? 0}</span>
          <span className="admin-kpi-sub">Follows · Friendships · Group memberships</span>
        </div>
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">Cross-Department Ties</span>
          <span className="admin-kpi-val gold">{summary.cross_department_edges ?? 0}</span>
          <span className="admin-kpi-sub">Interdisciplinary campus connections</span>
        </div>
      </div>

      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Interactive Institutional Collaboration Network</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Click any researcher node to inspect their recorded publications, discussion exchanges, and social links. Solid edges = research collaboration; dashed edges = social.
            </p>
          </div>
          <select
            className="select"
            style={{ width: 250 }}
            value={collabType}
            onChange={(e) => setCollabType(e.target.value)}
            aria-label="Filter by collaboration type"
          >
            <option value="all">All Recorded Connections</option>
            <option value="collaborations_only">Research Collaborations Only</option>
            <option value="shared_publications">Shared Publications (Co-Authors)</option>
            <option value="shared_documents">Shared Document Access Projects</option>
            <option value="research_discussions">Research Discussions (Post Replies)</option>
            <option value="co_saves">Shared Saved Research Topics</option>
            <option value="social_only">Social Connections Only</option>
            <option value="follows">Follows (Social)</option>
            <option value="friendships">Friendships (Social)</option>
            <option value="groups">Group Memberships (Social)</option>
          </select>
        </div>

        <div className="tag-row" style={{ marginBottom: 14 }}>
          {Object.entries(counts).map(([k, v]) => (
            <span key={k} className="tag-pill">{k}: {v}</span>
          ))}
        </div>

        {loading && !data ? (
          <p className="page-sub">Building institutional collaboration graph...</p>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: selectedNode ? "minmax(0, 1.7fr) minmax(260px, 1fr)" : "1fr", gap: 16 }}>
            <InteractiveNetworkGraph
              nodes={nodes}
              edges={edges}
              selectedNodeId={selectedNodeId}
              onSelectNode={setSelectedNodeId}
            />
            {selectedNode && (
              <div className="admin-drill-col" style={{ maxHeight: 480, overflowY: "auto" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
                  <div>
                    <h4 style={{ margin: 0 }}>{selectedNode.name}</h4>
                    <div className="page-sub" style={{ fontSize: 12 }}>
                      {selectedNode.department} · {selectedNode.role}
                    </div>
                  </div>
                  <button type="button" className="btn-ghost" onClick={() => setSelectedNodeId(null)}>✕</button>
                </div>
                <div className="tag-row" style={{ marginTop: 8 }}>
                  {(selectedNode.interests || []).map((i) => (
                    <span key={i} className="tag-pill">{i}</span>
                  ))}
                </div>
                <div className="field-label">Recorded Connections ({selectedEdges.length})</div>
                <div className="admin-feed-list" style={{ maxHeight: 310 }}>
                  {selectedEdges.map((e, idx) => {
                    const peer = e.source === selectedNode.id
                      ? `${e.target_name} (${e.target_dept})`
                      : `${e.source_name} (${e.source_dept})`;
                    return (
                      <div key={idx} className="admin-feed-row">
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontSize: 12.5, fontWeight: 600 }}>{peer}</div>
                          <div className="page-sub" style={{ fontSize: 11.5 }}>{e.label}</div>
                        </div>
                        <span className={`admin-status-pill ${e.category === "collaboration" ? "active" : "neutral"}`}>
                          {e.collaboration_type}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Recorded Collaboration Edges ({edges.filter((e) => e.category === "collaboration").length})</h3>
          </div>
          <div className="admin-feed-list">
            {edges.slice(0, 25).map((e, idx) => (
              <div key={idx} className="admin-feed-row">
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>
                    {e.source_name} ({e.source_dept}) ↔ {e.target_name} ({e.target_dept})
                  </div>
                  <div className="page-sub" style={{ fontSize: 11.8 }}>
                    {e.label} {e.cross_department ? "· Cross-Department" : ""}
                  </div>
                </div>
                <span className={`admin-status-pill ${e.category === "collaboration" ? "active" : "neutral"}`}>
                  {e.collaboration_type}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Resolved Co-Author Entities &amp; Topic Ties</h3>
          </div>
          <div className="admin-feed-list">
            {(data?.author_entities || []).slice(0, 8).map((a) => (
              <div key={a.canonical_name} className="admin-feed-row">
                <div>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>{a.canonical_name}</div>
                  <div className="page-sub" style={{ fontSize: 11.5 }}>
                    Depts: {(a.departments || []).join(", ") || "Multi"} · {a.mention_count} mentions
                  </div>
                </div>
                <span className="admin-status-pill neutral">{a.paper_count} papers</span>
              </div>
            ))}
            {(data?.topic_relationships || []).slice(0, 6).map((tr, i) => (
              <div key={`tp-${i}`} className="admin-feed-row">
                <span style={{ fontSize: 12.5 }}>{tr.topic_a} ↔ {tr.topic_b}</span>
                <span className="admin-status-pill neutral">{tr.shared_posts} posts</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
