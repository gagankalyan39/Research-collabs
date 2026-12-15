import React, { useEffect, useState } from "react";
import { apiGet, apiPost, formatRelativeDate } from "../api";

export function TrendsMonitoringView({ user, onOpenPost, notify }) {
  const [windowDays, setWindowDays] = useState(7);
  const [department, setDepartment] = useState("");
  const [trends, setTrends] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const isAdmin = String(user?.role || "").toLowerCase() === "admin";
  const [alerts, setAlerts] = useState([]);
  const [alertStatusFilter, setAlertStatusFilter] = useState("");
  const [alertsLoading, setAlertsLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [reviewingId, setReviewingId] = useState(null);

  const loadTrends = async (wd = windowDays, dept = department) => {
    setLoading(true);
    setError("");
    try {
      const qs = new URLSearchParams({ window_days: String(wd) });
      if (dept) qs.set("department", dept);
      const data = await apiGet(`/trends?${qs.toString()}`);
      setTrends(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const loadAlerts = async (st = alertStatusFilter) => {
    if (!isAdmin) return;
    setAlertsLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "80" });
      if (st) qs.set("status", st);
      const rows = await apiGet(`/admin/monitoring/alerts?${qs.toString()}`);
      setAlerts(Array.isArray(rows) ? rows : []);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setAlertsLoading(false);
    }
  };

  useEffect(() => {
    loadTrends(windowDays, department);
  }, [windowDays, department]);

  useEffect(() => {
    if (isAdmin) loadAlerts(alertStatusFilter);
  }, [isAdmin, alertStatusFilter]);

  const handleRescan = async () => {
    if (!isAdmin || scanning) return;
    setScanning(true);
    try {
      const res = await apiPost(`/admin/monitoring/scan?window_days=${windowDays}`);
      setTrends(res.trends);
      setAlerts(Array.isArray(res.alerts) ? res.alerts : []);
      notify?.(`Scan complete — ${res.alerts_count} alert(s) evaluated.`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setScanning(false);
    }
  };

  const handleReviewAlert = async (alertId, status) => {
    if (!isAdmin || reviewingId === alertId) return;
    setReviewingId(alertId);
    try {
      const upd = await apiPost(`/admin/monitoring/alerts/${alertId}/review`, { status });
      setAlerts((prev) => prev.map((a) => (a.id === alertId ? { ...a, ...upd } : a)));
      notify?.(`Alert #${alertId} marked "${status}".`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setReviewingId(null);
    }
  };

  const spikes = trends?.spike_episodes || [];
  const topTopics = trends?.top_topics || [];
  const deptBreakdown = trends?.department_trends || [];

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Research Trends &amp; Monitoring</h1>
          <p className="page-sub">
            Sliding-window burst detection ({trends?.method || "z-score & growth ratio"}) separating genuine topic spikes from steady baseline popularity, plus explainable moderation alerts.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {[
            { days: 1, label: "Daily (24h)" },
            { days: 7, label: "Weekly (7d)" },
            { days: 30, label: "Monthly (30d)" },
          ].map((w) => (
            <button
              key={w.days}
              type="button"
              className={`tab-chip ${windowDays === w.days ? "active" : ""}`}
              onClick={() => setWindowDays(w.days)}
            >
              {w.label}
            </button>
          ))}
          <select
            className="select"
            style={{ width: 170 }}
            value={department}
            onChange={(e) => setDepartment(e.target.value)}
          >
            <option value="">All Departments</option>
            {["CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"].map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {/* Spike Burst Episodes */}
      <div className="card" style={{ marginBottom: 18 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <h3 style={{ margin: 0 }}>Sudden Topic Spikes Detected</h3>
          <span className="tag-pill">{spikes.length} active/historical bursts</span>
        </div>
        {loading ? (
          <p className="page-sub">Analyzing sliding-window topic velocity...</p>
        ) : spikes.length === 0 ? (
          <p className="page-sub">No abnormal topic surges detected under the current filter.</p>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 12 }}>
            {spikes.map((sp, i) => (
              <div key={i} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 6, marginBottom: 4 }}>
                  <span className="why-pill" style={{ marginBottom: 0 }}>⚡ z = {sp.z_score}</span>
                  <span className="tag-pill">{sp.growth_ratio}x baseline</span>
                </div>
                <div style={{ fontWeight: 700, fontSize: 15, margin: "4px 0" }}>{sp.topic}</div>
                <div className="page-sub" style={{ fontSize: 12 }}>
                  Peak events: <strong>{sp.spike_count}</strong> (baseline {sp.baseline_mean})
                  <br />
                  Window: {sp.window_start} → {sp.window_end}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Topic Frequency & Department Breakdown */}
      <div className="feed-layout" style={{ gridTemplateColumns: "1.4fr 1fr", marginBottom: 18 }}>
        <div className="card">
          <h3 style={{ margin: "0 0 10px" }}>Trending Topics (z-score ranked)</h3>
          {topTopics.length === 0 ? (
            <p className="page-sub">No topic activity recorded in selected filters.</p>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                <thead>
                  <tr style={{ borderBottom: "1px solid var(--border)", textAlign: "left", color: "var(--muted)" }}>
                    <th style={{ padding: "8px 6px" }}>Topic</th>
                    <th style={{ padding: "8px 6px" }}>Recent</th>
                    <th style={{ padding: "8px 6px" }}>Baseline Mean</th>
                    <th style={{ padding: "8px 6px" }}>Growth</th>
                    <th style={{ padding: "8px 6px" }}>Z-Score</th>
                    <th style={{ padding: "8px 6px" }}>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {topTopics.slice(0, 15).map((t) => (
                    <tr key={t.topic} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td style={{ padding: "8px 6px", fontWeight: 600 }}>{t.topic}</td>
                      <td style={{ padding: "8px 6px" }}>{t.current_count}</td>
                      <td style={{ padding: "8px 6px" }}>{t.baseline_mean}</td>
                      <td style={{ padding: "8px 6px" }}>{t.growth_ratio}x</td>
                      <td style={{ padding: "8px 6px" }}>{t.z_score}</td>
                      <td style={{ padding: "8px 6px" }}>
                        <span className="tag-pill" style={t.is_spike ? { color: "#f6d57a" } : {}}>
                          {t.is_spike ? "⚡ Spike" : "Steady"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 10px" }}>Department Activity Share</h3>
          {deptBreakdown.length === 0 ? (
            <p className="page-sub">No department activity found.</p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {deptBreakdown.map((d) => {
                const maxVal = Math.max(...deptBreakdown.map((x) => x.events), 1);
                const pct = Math.round((d.events / maxVal) * 100);
                return (
                  <div key={d.department}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, marginBottom: 4 }}>
                      <strong>{d.department}</strong>
                      <span className="page-sub">{d.events} events ({d.top_topics?.[0]?.[0] || "mixed"})</span>
                    </div>
                    <div style={{ height: 8, background: "var(--bg)", borderRadius: 6, overflow: "hidden" }}>
                      <div style={{ width: `${pct}%`, height: "100%", background: "var(--gold)" }} />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* D. Admin Monitoring & Explainable Spam Alerts */}
      <div className="card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: 0 }}>Admin Safety &amp; Anomaly Review Queue</h3>
            <p className="page-sub" style={{ marginTop: 4 }}>
              Explainable rules flag coordinated spam, duplicate promotional posts, and engagement anomalies for human admin confirmation (zero automatic bans).
            </p>
          </div>
          {isAdmin && (
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <select
                className="select"
                style={{ width: 150 }}
                value={alertStatusFilter}
                onChange={(e) => setAlertStatusFilter(e.target.value)}
              >
                <option value="">All Statuses</option>
                <option value="open">Open Review</option>
                <option value="reviewed_confirmed">Confirmed</option>
                <option value="dismissed">Dismissed</option>
              </select>
              <button type="button" className="btn-primary" disabled={scanning} onClick={handleRescan}>
                {scanning ? "Scanning..." : "⟳ Run Monitoring Scan"}
              </button>
            </div>
          )}
        </div>

        {!isAdmin ? (
          <div className="alert">
            Moderation alerts &amp; suspicious account review are restricted to accounts with the <strong>admin</strong> role.
            You can switch role or sign in with an institutional admin account to audit anomaly alerts.
          </div>
        ) : alertsLoading ? (
          <p className="page-sub">Loading monitoring alerts...</p>
        ) : alerts.length === 0 ? (
          <p className="page-sub">No alerts match the current filter.</p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {alerts.map((al) => (
              <div key={al.id} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap", marginBottom: 4 }}>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    <span className="tag-pill">{al.alert_type}</span>
                    <span className="tag-pill" style={{ color: al.severity === "high" ? "#f87171" : "#f6d57a" }}>
                      {al.severity?.toUpperCase()}
                    </span>
                    <span className="tag-pill">Status: {al.status}</span>
                  </div>
                  <span className="page-sub" style={{ fontSize: 11.5 }}>{formatRelativeDate(al.created_at)}</span>
                </div>
                <div style={{ fontWeight: 700, marginBottom: 4 }}>{al.title}</div>
                <p className="page-sub" style={{ fontSize: 12.8, margin: "0 0 8px" }}>{al.reason}</p>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {al.target_type === "post" && /^\d+$/.test(String(al.target_id)) && (
                    <button type="button" className="btn-secondary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => onOpenPost?.(Number(al.target_id))}>
                      Inspect Flagged Post
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn-danger"
                    style={{ padding: "5px 10px", fontSize: 12 }}
                    disabled={reviewingId === al.id || al.status === "reviewed_confirmed"}
                    onClick={() => handleReviewAlert(al.id, "reviewed_confirmed")}
                  >
                    Confirm Violation
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    style={{ padding: "5px 10px", fontSize: 12 }}
                    disabled={reviewingId === al.id || al.status === "dismissed"}
                    onClick={() => handleReviewAlert(al.id, "dismissed")}
                  >
                    Dismiss Alert
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
