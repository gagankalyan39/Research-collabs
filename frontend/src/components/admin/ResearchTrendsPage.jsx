import React, { useEffect, useState } from "react";
import { apiGet } from "../../api";
import { AdminLineChart } from "./AdminCharts";

const DEPT_COLORS = ["#e2b33b", "#34d399", "#60a5fa", "#f472b6", "#a78bfa", "#fb923c"];

export function ResearchTrendsPage({ filters, notify }) {
  const [windowDays, setWindowDays] = useState(7); // 1=daily, 7=weekly, 30=monthly
  const [topCount, setTopCount] = useState(10); // 10 | 20
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setLoading(true);
    const qs = new URLSearchParams({ window_days: String(windowDays) });
    if (filters.department) qs.set("department", filters.department);
    if (filters.dateRange) qs.set("date_range", filters.dateRange);
    if (filters.dateFrom) qs.set("date_from", filters.dateFrom);
    if (filters.dateTo) qs.set("date_to", filters.dateTo);
    apiGet(`/analytics/trends?${qs.toString()}`)
      .then(setData)
      .catch((e) => notify?.(e.message))
      .finally(() => setLoading(false));
  }, [windowDays, filters.department, filters.dateRange, filters.dateFrom, filters.dateTo, filters.refreshKey]);

  const listTopics = topCount === 10 ? (data?.top_10_topics || []) : (data?.top_20_topics || []);
  const spikes = data?.spike_episodes || [];
  const steadyPopular = data?.consistently_popular_topics || [];
  const emerging = data?.emerging_topics || [];
  const matrix = data?.topic_department_matrix || [];
  const deptKeys = Array.from(
    new Set(matrix.flatMap((m) => Object.keys(m.departments || {})))
  ).sort();
  const series = (data?.chart_topics || []).map((tp, idx) => ({
    key: tp,
    label: tp,
    color: DEPT_COLORS[idx % DEPT_COLORS.length],
  }));

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Research Trend Intelligence &amp; Sliding-Window Spike Detection</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Method: {data?.method || "Sliding-Window 90%-Trimmed Z-Score & Growth Ratio"}
              {data?.observation_start ? ` · Observed: ${data.observation_start} to ${data.observation_end}` : ""}
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <div className="admin-seg-tabs" style={{ padding: 2 }}>
              {[
                { d: 1, lbl: "Daily (24h)" },
                { d: 7, lbl: "Weekly (7d)" },
                { d: 30, lbl: "Monthly (30d)" },
              ].map((w) => (
                <button
                  key={w.d}
                  type="button"
                  className={`admin-seg-btn ${windowDays === w.d ? "active" : ""}`}
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  onClick={() => setWindowDays(w.d)}
                >
                  {w.lbl}
                </button>
              ))}
            </div>
            <div className="admin-seg-tabs" style={{ padding: 2 }}>
              {[10, 20].map((n) => (
                <button
                  key={n}
                  type="button"
                  className={`admin-seg-btn ${topCount === n ? "active" : ""}`}
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  onClick={() => setTopCount(n)}
                >
                  Top {n}
                </button>
              ))}
            </div>
          </div>
        </div>

        <AdminLineChart
          data={data?.time_series_by_topic || []}
          xKey="period"
          series={series}
          height={230}
        />
      </div>

      {/* Sudden Topic Spikes vs Consistently Popular */}
      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Sudden Topic Activity Spikes ({spikes.length})</h3>
            <span className="admin-status-pill blocked">Emerging Burst (Z ≥ 6, Growth ≥ 4x)</span>
          </div>
          <div className="admin-feed-list">
            {spikes.length === 0 ? (
              <p className="page-sub">No anomalous statistical spikes detected in this slice.</p>
            ) : (
              spikes.map((ep, idx) => (
                <div key={`${ep.topic}-${idx}`} className="admin-feed-row">
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 13.5 }}>#{ep.topic}</div>
                    <div className="page-sub" style={{ fontSize: 12 }}>
                      Dept: {ep.department} · Window: {ep.window_start} → {ep.window_end}
                    </div>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <span className="admin-status-pill blocked">Z={ep.z_score} · {ep.growth_ratio}x</span>
                    <div className="page-sub" style={{ fontSize: 11.5, marginTop: 2 }}>
                      {ep.spike_count} vs {ep.baseline_mean} baseline
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Emerging vs Consistently Popular Topics</h3>
            <span className="page-sub" style={{ fontSize: 12 }}>
              {emerging.length} emerging · {steadyPopular.length} steady
            </span>
          </div>
          <div className="admin-feed-list">
            {steadyPopular.slice(0, 8).map((t) => (
              <div key={t.topic} className="admin-feed-row">
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{t.topic}</div>
                  <div className="page-sub" style={{ fontSize: 11.8 }}>
                    Primary Dept: {t.department} · Period: {t.observation_period}
                  </div>
                </div>
                <span className="admin-status-pill active">
                  Steady Popular · {t.total_count} total
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Top 10 / Top 20 Detailed Ranking Table */}
      <div className="admin-card">
        <div className="admin-card-head">
          <h3>Top {topCount} Research Topics ({windowDays === 1 ? "Daily" : windowDays === 7 ? "Weekly" : "Monthly"} Window)</h3>
          {loading && <span className="page-sub">Refreshing...</span>}
        </div>
        <div style={{ overflowX: "auto" }}>
          <table className="admin-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Topic</th>
                <th>Top Dept</th>
                <th>Window / Prior</th>
                <th>Total</th>
                <th>Direction &amp; Growth</th>
                <th>Classification</th>
              </tr>
            </thead>
            <tbody>
              {listTopics.map((t, idx) => (
                <tr key={t.topic}>
                  <td>{idx + 1}</td>
                  <td><strong>{t.topic}</strong></td>
                  <td><span className="tag-pill">{t.department}</span></td>
                  <td>{t.window_count} / {t.previous_count}</td>
                  <td>{t.total_count}</td>
                  <td>
                    <span style={{ color: t.trend_direction === "up" ? "var(--teal)" : "var(--text-muted)", fontWeight: 600 }}>
                      {t.trend_direction === "up" ? "↑" : t.trend_direction === "down" ? "↓" : "→"}{" "}
                      {t.growth_pct > 0 ? `+${t.growth_pct}%` : `${t.growth_pct}%`} ({t.growth_ratio}x)
                    </span>
                  </td>
                  <td>
                    <span className={`admin-status-pill ${t.classification === "emerging_spike" ? "blocked" : t.classification === "growing" ? "active" : "neutral"}`}>
                      {t.classification === "emerging_spike"
                        ? "Emerging Spike"
                        : t.classification === "growing"
                        ? "Growing"
                        : "Consistently Popular"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Department Distribution Matrix & Related Research Topics */}
      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Research Topic Distribution by Department</h3>
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="admin-heatmap-table">
              <thead>
                <tr>
                  <th>Topic</th>
                  {deptKeys.map((d) => <th key={d}>{d}</th>)}
                </tr>
              </thead>
              <tbody>
                {matrix.slice(0, 10).map((row) => {
                  const mx = Math.max(...Object.values(row.departments || {}).map(Number), 1);
                  return (
                    <tr key={row.topic}>
                      <th style={{ textAlign: "left", maxWidth: 160, overflow: "hidden", textOverflow: "ellipsis" }}>{row.topic}</th>
                      {deptKeys.map((d) => {
                        const v = Number((row.departments || {})[d] || 0);
                        const alpha = v > 0 ? 0.14 + 0.65 * (v / mx) : 0.02;
                        return (
                          <td
                            key={d}
                            style={{
                              background: v > 0 ? `rgba(52, 211, 153, ${alpha.toFixed(2)})` : "rgba(255,255,255,0.02)",
                              color: alpha > 0.5 ? "#09090b" : "#e4e4e7",
                            }}
                          >
                            {v || "·"}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Related &amp; Co-Occurring Research Topics</h3>
          </div>
          <div className="admin-feed-list">
            {(data?.related_topics || []).length === 0 ? (
              <p className="page-sub">No topic co-occurrences found in filter range.</p>
            ) : (
              data.related_topics.map((rel, idx) => (
                <div key={`${rel.topic_a}-${rel.topic_b}-${idx}`} className="admin-feed-row">
                  <span style={{ fontSize: 13 }}>{rel.topic_a} + {rel.topic_b}</span>
                  <span className="admin-status-pill neutral">{rel.shared_posts} shared posts</span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
