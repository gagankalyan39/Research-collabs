import React, { useEffect, useMemo, useState } from "react";
import { apiGet } from "../../api";
import { AdminBarChart, AdminDonutChart, AdminHeatmap, AdminLineChart } from "./AdminCharts";

export function DepartmentAnalyticsPage({ filters, selectedDept, onSelectDept, notify }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [metric, setMetric] = useState("activity_events");

  useEffect(() => {
    setLoading(true);
    const qs = new URLSearchParams();
    if (selectedDept) qs.set("department", selectedDept);
    if (filters.topic) qs.set("topic", filters.topic);
    if (filters.dateRange) qs.set("date_range", filters.dateRange);
    if (filters.dateFrom) qs.set("date_from", filters.dateFrom);
    if (filters.dateTo) qs.set("date_to", filters.dateTo);
    apiGet(`/analytics/departments?${qs.toString()}`)
      .then(setData)
      .catch((e) => notify?.(e.message))
      .finally(() => setLoading(false));
  }, [selectedDept, filters.topic, filters.dateRange, filters.dateFrom, filters.dateTo, filters.refreshKey]);

  const depts = data?.departments || [];
  const trends = useMemo(() => {
    const raw = data?.activity_trends || [];
    const byMonth = new Map();
    const deptSet = new Set();
    raw.forEach((r) => {
      deptSet.add(r.department);
      if (!byMonth.has(r.month)) byMonth.set(r.month, { month: r.month });
      byMonth.get(r.month)[r.department] = r.events;
    });
    return {
      rows: Array.from(byMonth.values()),
      series: Array.from(deptSet).slice(0, 5).map((d) => ({ key: d, label: d })),
    };
  }, [data]);

  const selectedInterests = useMemo(() => {
    const map = data?.interests_by_department || [];
    if (selectedDept) {
      const hit = map.find((x) => x.department === selectedDept);
      return (hit?.top_interests || []).map((it) => ({ topic: it.interest, count: it.count }));
    }
    return data?.overall_interest_distribution || [];
  }, [data, selectedDept]);

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Department Comparison {selectedDept ? `· ${selectedDept} Spotlight` : ""}</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Click any department bar or table row to isolate that department’s research profile.
            </p>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {selectedDept && (
              <button type="button" className="btn-secondary" style={{ fontSize: 12 }} onClick={() => onSelectDept(null)}>
                Clear Dept Spotlight
              </button>
            )}
            {[
              { id: "activity_events", label: "Activity" },
              { id: "researchers", label: "Researchers" },
              { id: "papers", label: "Papers" },
              { id: "posts", label: "Posts" },
              { id: "saves", label: "Saves" },
            ].map((m) => (
              <button
                key={m.id}
                type="button"
                className={`tab-chip ${metric === m.id ? "active" : ""}`}
                style={{ padding: "5px 11px", fontSize: 12 }}
                onClick={() => setMetric(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>
        {loading && !data ? (
          <p className="page-sub">Loading department analytics...</p>
        ) : (
          <AdminBarChart
            data={depts}
            labelKey="department"
            valueKey={metric}
            selectedValue={selectedDept}
            onSelect={(d) => onSelectDept(selectedDept === d.department ? null : d.department)}
          />
        )}
      </div>

      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Research Interests Distribution {selectedDept ? `(${selectedDept})` : "(Campus)"}</h3>
          </div>
          <AdminDonutChart data={selectedInterests} labelKey="topic" valueKey="count" />
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Department Activity Trend Over Time</h3>
          </div>
          <AdminLineChart data={trends.rows} xKey="month" series={trends.series} />
        </div>
      </div>

      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Cross-Department Research Discussions Matrix</h3>
            <span className="page-sub" style={{ fontSize: 12 }}>Commenter dept → Author dept</span>
          </div>
          <AdminHeatmap
            rows={data?.cross_department_interactions || []}
            fromKey="from_dept"
            toKey="to_dept"
            valueKey="weight"
          />
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Department Engagement Table</h3>
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="admin-table">
              <thead>
                <tr>
                  <th>Dept</th>
                  <th>Researchers</th>
                  <th>Papers</th>
                  <th>Posts / Comments</th>
                  <th>Saves</th>
                  <th>Engagement / Mem</th>
                </tr>
              </thead>
              <tbody>
                {depts.map((d) => (
                  <tr
                    key={d.department}
                    style={{ cursor: "pointer", background: selectedDept === d.department ? "rgba(226,179,59,0.08)" : undefined }}
                    onClick={() => onSelectDept(selectedDept === d.department ? null : d.department)}
                  >
                    <td><strong>{d.department}</strong></td>
                    <td>{d.researchers} ({d.students}s / {d.faculty_and_researchers}f)</td>
                    <td>{d.papers}</td>
                    <td>{d.posts} / {d.comments}</td>
                    <td>{d.saves}</td>
                    <td style={{ color: "var(--gold)", fontWeight: 700 }}>{d.engagement_score}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {selectedDept && (data?.selected_department_researchers || []).length > 0 && (
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>{selectedDept} Top Researchers</h3>
            <span className="page-sub" style={{ fontSize: 12 }}>Ranked by research activity</span>
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="admin-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Role</th>
                  <th>Interests</th>
                  <th>Posts</th>
                  <th>Saves</th>
                  <th>Activity</th>
                </tr>
              </thead>
              <tbody>
                {data.selected_department_researchers.map((r) => (
                  <tr key={r.id}>
                    <td><strong>{r.name}</strong></td>
                    <td><span className="tag-pill">{r.role}</span></td>
                    <td style={{ maxWidth: 320 }}>
                      <div className="tag-row" style={{ marginBottom: 0 }}>
                        {(r.interests || []).slice(0, 3).map((i) => (
                          <span key={i} className="tag-pill">{i}</span>
                        ))}
                      </div>
                    </td>
                    <td>{r.posts}</td>
                    <td>{r.saves}</td>
                    <td><strong>{r.events}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
