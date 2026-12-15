import React from "react";
import { AdminBarChart, AdminDonutChart, AdminLineChart } from "./AdminCharts";

export function OverviewAndDrilldown({
  data,
  loading,
  drill,
  drillLoading,
  selDept,
  selTopic,
  selMemberId,
  onDrilldown,
  onNavigateSection,
  auditLogs = [],
}) {
  const ov = data?.overview || {};
  const live = data?.live_platform_state || {};
  const ls = live.summary || {};
  const monthly = data?.activity_by_month || [];
  const duck = data?.duckdb_lakehouse || {};
  const duckWeekly = duck?.weekly_activity_series || [];
  const duckTotal = duckWeekly.reduce((a, w) => a + Number(w.total || 0), 0);

  const kpis = [
    { label: "Total Registered Members", val: ov.registered_accounts, sub: `${ls.active_sessions ?? 0} active sessions · ${ls.blocked_accounts ?? 0} blocked`, nav: "members" },
    { label: "Directory Researchers", val: ov.total_members, sub: `${ov.active_members ?? 0} active in filter window` },
    { label: "Students", val: ov.total_students, sub: "Institutional student role" },
    { label: "Faculty & Researchers", val: ov.total_faculty_and_researchers, sub: "Academic staff & fellows" },
    { label: "Total Research Papers", val: ov.total_papers, sub: `${ls.public_papers ?? 0} public · ${ls.shared_papers ?? 0} shared · ${ls.private_papers ?? 0} private`, nav: "papers" },
    { label: "Uploaded & Library PDFs", val: ov.uploaded_pdfs, sub: "Local & departmental PDF files", nav: "papers" },
    { label: "Research Posts", val: ov.total_posts, sub: `${ls.content_shares ?? 0} recorded shares` },
    { label: "Comments & Replies", val: ov.total_comments, sub: "Threaded research discussions" },
    { label: "Library Saves", val: ov.total_library_saves, sub: "Campus + personal saved collections", nav: "papers" },
    { label: "Research Groups", val: ov.total_groups ?? ls.groups_total, sub: `${ls.group_messages ?? 0} group messages` },
    { label: "Total Research Activity", val: ov.total_events, sub: "Views, searches, saves & interactions" },
    { label: "Cross-Dept Collaborations", val: ov.cross_department_collaborations, sub: `${ov.total_follows ?? 0} researcher follow ties`, nav: "network" },
  ];

  const topicDetail = drill?.topic_detail || null;
  const memberDetail = drill?.member_detail || null;

  return (
    <div style={{ display: "grid", gap: 18 }}>
      {/* 12 Live Institutional KPIs */}
      <div className="admin-kpi-grid">
        {kpis.map((k) => (
          <div
            key={k.label}
            className={`admin-kpi-card ${k.nav ? "clickable" : ""}`}
            onClick={() => k.nav && onNavigateSection?.(k.nav)}
            role={k.nav ? "button" : undefined}
            tabIndex={k.nav ? 0 : undefined}
          >
            <span className="admin-kpi-label">{k.label}</span>
            <span className="admin-kpi-val gold">{Number(k.val || 0).toLocaleString()}</span>
            <span className="admin-kpi-sub">{k.sub}</span>
          </div>
        ))}
      </div>

      {/* Mandatory F9 4-Level Hierarchical Drill-Down */}
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>F9 Hierarchical Analytics: University → Department → Topic → Member</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Click any department, topic, or member to inspect scoped research papers, discussions, trends, and permitted activity.
            </p>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <button
              type="button"
              className={`tab-chip ${!selDept && !selTopic ? "active" : ""}`}
              onClick={() => onDrilldown(null, null, null)}
            >
              XYZ University
            </button>
            {selDept && (
              <button
                type="button"
                className={`tab-chip ${selDept && !selTopic ? "active" : ""}`}
                onClick={() => onDrilldown(selDept, null, null)}
              >
                → {selDept}
              </button>
            )}
            {selTopic && (
              <button
                type="button"
                className={`tab-chip ${selTopic && !selMemberId ? "active" : ""}`}
                onClick={() => onDrilldown(selDept, selTopic, null)}
              >
                → #{selTopic}
              </button>
            )}
            {memberDetail && (
              <span className="admin-status-pill active">→ {memberDetail.name}</span>
            )}
          </div>
        </div>

        {drillLoading || (loading && !drill) ? (
          <p className="page-sub">Updating institutional hierarchy...</p>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12 }}>
            <div className="admin-drill-col">
              <h4>1. Departments</h4>
              <div className="admin-feed-list" style={{ maxHeight: 240 }}>
                {(drill?.departments || []).map((d) => (
                  <button
                    key={d.department}
                    type="button"
                    className={`admin-drill-item ${selDept === d.department ? "active" : ""}`}
                    onClick={() => onDrilldown(d.department, null, null)}
                  >
                    <strong>{d.department}</strong>
                    <span>{d.members} researchers · {d.events} events</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="admin-drill-col">
              <h4>2. Research Topics {selDept ? `(${selDept})` : "(All)"}</h4>
              <div className="admin-feed-list" style={{ maxHeight: 240 }}>
                {(drill?.topics || []).map((t) => (
                  <button
                    key={t.topic}
                    type="button"
                    className={`admin-drill-item ${selTopic === t.topic ? "active" : ""}`}
                    onClick={() => onDrilldown(selDept, t.topic, null)}
                  >
                    <span className="truncate">{t.topic}</span>
                    <span>{t.events} ev · {t.members} mem</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="admin-drill-col">
              <h4>3. Members ({(drill?.members || []).length})</h4>
              <div className="admin-feed-list" style={{ maxHeight: 240 }}>
                {(drill?.members || []).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    className={`admin-drill-item ${selMemberId === m.id ? "active" : ""}`}
                    onClick={() => onDrilldown(selDept, selTopic, m.id)}
                  >
                    <span className="truncate">{m.name} ({m.department})</span>
                    <span>{m.posts}p · {m.saves}s</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* Level 3 Detail: Topic Intelligence when a topic is chosen */}
        {topicDetail && (
          <div className="admin-drill-detail">
            <div className="admin-card-head" style={{ marginBottom: 10 }}>
              <h4 style={{ margin: 0 }}>Topic Intelligence: #{topicDetail.topic}</h4>
              <span className="admin-status-pill neutral">
                {topicDetail.papers?.length || 0} papers · {topicDetail.discussions?.length || 0} discussions
              </span>
            </div>
            <div className="admin-grid-2">
              <div>
                <div className="field-label" style={{ marginTop: 0 }}>Activity Over Time</div>
                <AdminLineChart
                  data={topicDetail.activity_over_time || []}
                  xKey="month"
                  series={[{ key: "events", label: "Topic Events", color: "#e2b33b" }]}
                  height={165}
                />
              </div>
              <div>
                <div className="field-label" style={{ marginTop: 0 }}>Department Distribution</div>
                <AdminDonutChart
                  data={topicDetail.department_distribution || []}
                  labelKey="department"
                  valueKey="events"
                  size={130}
                />
              </div>
            </div>
            <div className="admin-grid-2" style={{ marginTop: 12 }}>
              <div>
                <div className="field-label" style={{ marginTop: 0 }}>Relevant Papers</div>
                <div className="admin-feed-list" style={{ maxHeight: 170 }}>
                  {(topicDetail.papers || []).map((p) => (
                    <div key={p.paper_id} className="admin-feed-row">
                      <span className="truncate" style={{ fontSize: 12.5 }}>{p.title}</span>
                      <span className="admin-status-pill neutral">{p.published_year || "—"}</span>
                    </div>
                  ))}
                  {(!topicDetail.papers || topicDetail.papers.length === 0) && (
                    <span className="page-sub">No indexed papers matched this topic.</span>
                  )}
                </div>
              </div>
              <div>
                <div className="field-label" style={{ marginTop: 0 }}>Research Discussions</div>
                <div className="admin-feed-list" style={{ maxHeight: 170 }}>
                  {(topicDetail.discussions || []).map((p) => (
                    <div key={p.id} className="admin-feed-row">
                      <div style={{ minWidth: 0 }}>
                        <div className="truncate" style={{ fontSize: 12.5, fontWeight: 600 }}>{p.title}</div>
                        <div className="page-sub" style={{ fontSize: 11.5 }}>{p.author_name} · {p.department}</div>
                      </div>
                      <span className="admin-status-pill neutral">{p.upvotes} votes</span>
                    </div>
                  ))}
                  {(!topicDetail.discussions || topicDetail.discussions.length === 0) && (
                    <span className="page-sub">No discussions tagged with this topic.</span>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Level 4 Detail: Permitted Member Research Summary */}
        {memberDetail && (
          <div className="admin-drill-detail">
            <div className="admin-card-head" style={{ marginBottom: 8 }}>
              <div>
                <h4 style={{ margin: 0 }}>{memberDetail.name}</h4>
                <div className="page-sub" style={{ fontSize: 12 }}>
                  {memberDetail.department} · {memberDetail.role} · {memberDetail.email}
                </div>
              </div>
              <div className="tag-row" style={{ marginBottom: 0 }}>
                {(memberDetail.activity_summary || []).map((a) => (
                  <span key={a.event_type} className="tag-pill">{a.event_type}: {a.count}</span>
                ))}
              </div>
            </div>
            {memberDetail.bio && <p className="page-sub" style={{ fontSize: 12.5, marginBottom: 10 }}>{memberDetail.bio}</p>}
            <div className="admin-grid-2">
              <div>
                <div className="field-label" style={{ marginTop: 0 }}>Recent Public Saves (Permitted Metadata)</div>
                <div className="admin-feed-list" style={{ maxHeight: 150 }}>
                  {(memberDetail.recent_saves || []).map((s, idx) => (
                    <div key={`${s.paper_id}-${idx}`} className="admin-feed-row">
                      <span className="truncate" style={{ fontSize: 12.5 }}>{s.title}</span>
                      <span className="page-sub" style={{ fontSize: 11 }}>{s.collection_name}</span>
                    </div>
                  ))}
                  {(!memberDetail.recent_saves || memberDetail.recent_saves.length === 0) && (
                    <span className="page-sub">No public saves recorded.</span>
                  )}
                </div>
              </div>
              <div>
                <div className="field-label" style={{ marginTop: 0 }}>Recent Public Posts</div>
                <div className="admin-feed-list" style={{ maxHeight: 150 }}>
                  {(memberDetail.recent_posts || []).map((p) => (
                    <div key={p.id} className="admin-feed-row">
                      <span className="truncate" style={{ fontSize: 12.5 }}>{p.title}</span>
                      <span className="admin-status-pill neutral">{p.upvotes} upvotes</span>
                    </div>
                  ))}
                  {(!memberDetail.recent_posts || memberDetail.recent_posts.length === 0) && (
                    <span className="page-sub">No posts recorded.</span>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Engagement Trend + DuckDB Parquet Lakehouse + Recent Audit Trail */}
      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Research Engagement Over Time</h3>
            <span className="page-sub" style={{ fontSize: 12 }}>Views · Searches · Saves</span>
          </div>
          <AdminLineChart
            data={monthly}
            xKey="month"
            series={[
              { key: "views", label: "Views", color: "#60a5fa" },
              { key: "searches", label: "Searches", color: "#34d399" },
              { key: "saves", label: "Saves", color: "#e2b33b" },
            ]}
            height={220}
          />
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>DuckDB Parquet Lakehouse OLAP</h3>
            <span className="admin-status-pill neutral">
              {duck.duckdb_enabled ? `${duckTotal.toLocaleString()} Parquet events` : "Disabled"}
            </span>
          </div>
          <AdminBarChart
            data={duck.parquet_department_saves || []}
            labelKey="department"
            valueKey="saves"
            secondaryKey="members"
            color="#34d399"
            emptyText="No Parquet files present in data/commons."
          />
          {duck.parquet_citations && (
            <div className="page-sub" style={{ fontSize: 12, marginTop: 10 }}>
              Parquet citations: <strong>{duck.parquet_citations.total_edges?.toLocaleString()}</strong> total edges (
              <strong>{duck.parquet_citations.internal_edges}</strong> internal)
            </div>
          )}
        </div>
      </div>

      {auditLogs.length > 0 && (
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Recent Admin Audit Events</h3>
            <button type="button" className="btn-ghost" onClick={() => onNavigateSection?.("members")}>
              View Full Audit Log →
            </button>
          </div>
          <div style={{ display: "grid", gap: 8 }}>
            {auditLogs.slice(0, 5).map((log) => (
              <div key={log.id} className="admin-feed-row">
                <div>
                  <span className="admin-status-pill neutral" style={{ marginRight: 8 }}>{log.action_type}</span>
                  <span style={{ fontSize: 12.8 }}>{log.admin_email} → {log.target_type} {log.target_id ? `#${log.target_id}` : ""}</span>
                </div>
                <span className="page-sub" style={{ fontSize: 11.5 }}>{String(log.created_at || "").slice(0, 19).replace("T", " ")}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
