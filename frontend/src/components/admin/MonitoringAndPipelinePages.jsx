import React, { useEffect, useMemo, useState } from "react";
import { apiGet, apiPost, formatRelativeDate } from "../../api";

export function MonitoringAlertsPage({ alerts = [], onAlertsUpdated, notify }) {
  const [statusFilter, setStatusFilter] = useState("open");
  const [severityFilter, setSeverityFilter] = useState("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [scanning, setScanning] = useState(false);
  const [reviewModal, setReviewModal] = useState(null);
  const [reviewStatus, setReviewStatus] = useState("investigated");
  const [reviewNote, setReviewNote] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const visibleAlerts = useMemo(() => {
    return alerts.filter((a) => {
      if (statusFilter !== "all" && a.status !== statusFilter) return false;
      if (severityFilter !== "all" && a.severity !== severityFilter) return false;
      if (typeFilter !== "all" && a.alert_type !== typeFilter) return false;
      return true;
    });
  }, [alerts, statusFilter, severityFilter, typeFilter]);

  const alertTypes = useMemo(
    () => Array.from(new Set(alerts.map((a) => a.alert_type).filter(Boolean))).sort(),
    [alerts]
  );

  const handleScan = async () => {
    setScanning(true);
    try {
      const res = await apiPost("/admin/monitoring/scan?window_days=7", {});
      onAlertsUpdated?.(Array.isArray(res?.alerts) ? res.alerts : []);
      notify?.(`Monitoring scan completed (${res?.alerts_count || 0} active alerts).`);
    } catch (e) {
      notify?.(e.message);
    } finally {
      setScanning(false);
    }
  };

  const handleSubmitReview = async (e) => {
    e.preventDefault();
    if (!reviewModal || submitting) return;
    setSubmitting(true);
    try {
      const updated = await apiPost(`/admin/monitoring/alerts/${reviewModal.id}/review`, {
        status: reviewStatus,
        moderation_notes: reviewNote.trim() || null,
      });
      onAlertsUpdated?.(alerts.map((a) => (a.id === updated.id ? updated : a)));
      setReviewModal(null);
      setReviewNote("");
      notify?.(`Alert #${updated.id} updated to ${updated.status}.`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Institutional Monitoring &amp; Incident Queue ({visibleAlerts.length} shown)</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Detects spam posts, duplicates, abnormal voting, topic spikes, user reports &amp; ingestion failures. No accounts are ever auto-banned from scores without admin confirmation.
            </p>
          </div>
          <button type="button" className="btn-primary" disabled={scanning} onClick={handleScan}>
            {scanning ? "Scanning..." : "Run Anomaly Scan"}
          </button>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 14 }}>
          <div className="admin-seg-tabs" style={{ padding: 2 }}>
            {[
              { id: "open", label: `Open (${alerts.filter((a) => a.status === "open").length})` },
              { id: "investigated", label: `Investigated (${alerts.filter((a) => a.status === "investigated").length})` },
              { id: "reviewed_confirmed", label: "Confirmed" },
              { id: "resolved", label: "Resolved" },
              { id: "dismissed", label: "Dismissed" },
              { id: "all", label: `All (${alerts.length})` },
            ].map((s) => (
              <button
                key={s.id}
                type="button"
                className={`admin-seg-btn ${statusFilter === s.id ? "active" : ""}`}
                style={{ padding: "5px 10px", fontSize: 12 }}
                onClick={() => setStatusFilter(s.id)}
              >
                {s.label}
              </button>
            ))}
          </div>

          <select className="select" style={{ width: 145 }} value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value)}>
            <option value="all">All Severities</option>
            <option value="high">High Severity</option>
            <option value="medium">Medium Severity</option>
            <option value="low">Low Severity</option>
          </select>

          <select className="select" style={{ width: 195 }} value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
            <option value="all">All Alert Types</option>
            {alertTypes.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </div>

        <div style={{ display: "grid", gap: 10 }}>
          {visibleAlerts.length === 0 ? (
            <p className="page-sub">No alerts match the selected filters.</p>
          ) : visibleAlerts.map((a) => (
            <div key={a.id} className="admin-feed-row" style={{ alignItems: "flex-start", flexDirection: "column", gap: 8 }}>
              <div style={{ width: "100%", display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginBottom: 4 }}>
                    <span className="admin-status-pill neutral">#{a.id}</span>
                    <span className={`admin-status-pill ${a.severity === "high" ? "blocked" : "neutral"}`}>
                      {String(a.severity || "medium").toUpperCase()}
                    </span>
                    <span className="admin-status-pill neutral">{a.alert_type}</span>
                    <span className={`admin-status-pill ${a.status === "open" ? "blocked" : a.status === "resolved" || a.status === "dismissed" ? "active" : "neutral"}`}>
                      {a.status}
                    </span>
                    <span className="page-sub" style={{ fontSize: 11.5 }}>
                      Target: {a.target_type} ({a.target_id}) · Detected {formatRelativeDate(a.created_at)}
                    </span>
                  </div>
                  <div style={{ fontWeight: 700, fontSize: 13.8 }}>{a.title}</div>
                  <div className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>{a.reason}</div>
                  {a.moderation_notes && (
                    <div className="page-sub" style={{ fontSize: 12, marginTop: 4, color: "var(--gold)" }}>
                      Admin note: {a.moderation_notes}
                    </div>
                  )}
                </div>

                <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
                  <button
                    type="button"
                    className="btn-secondary"
                    style={{ fontSize: 12, padding: "5px 11px" }}
                    onClick={() => {
                      setReviewModal(a);
                      setReviewStatus(a.status === "open" ? "investigated" : a.status);
                      setReviewNote(a.moderation_notes || "");
                    }}
                  >
                    Review &amp; Annotate
                  </button>
                </div>
              </div>

              {(a.action_history || []).length > 0 && (
                <div style={{ width: "100%", borderTop: "1px solid var(--border)", paddingTop: 6, fontSize: 11.5, color: "var(--text-soft)" }}>
                  Action history:{" "}
                  {a.action_history.map((h, idx) => (
                    <span key={idx} style={{ marginRight: 10 }}>
                      [{h.status}{h.note ? `: “${h.note}”` : ""}]
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      {reviewModal && (
        <div className="admin-modal-backdrop" role="dialog" aria-modal="true">
          <form className="admin-modal-card" onSubmit={handleSubmitReview}>
            <h3 style={{ margin: "0 0 6px" }}>Review Alert #{reviewModal.id}</h3>
            <p className="page-sub" style={{ fontSize: 12.5 }}>{reviewModal.title}</p>

            <label className="field-label">Disposition Status</label>
            <select className="select" value={reviewStatus} onChange={(e) => setReviewStatus(e.target.value)}>
              <option value="investigated">Investigated (Under Review)</option>
              <option value="reviewed_confirmed">Confirmed Anomaly / Violation</option>
              <option value="resolved">Resolved</option>
              <option value="dismissed">Dismiss False Positive</option>
              <option value="open">Reopen Alert</option>
            </select>

            <label className="field-label">Moderation Notes (stored in audit history)</label>
            <textarea
              className="textarea"
              rows={3}
              maxLength={950}
              placeholder="Document investigation findings or remediation action..."
              value={reviewNote}
              onChange={(e) => setReviewNote(e.target.value)}
            />

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
              <button type="button" className="btn-ghost" onClick={() => setReviewModal(null)}>Cancel</button>
              <button type="submit" className="btn-primary" disabled={submitting}>
                {submitting ? "Saving..." : "Save Disposition"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export function DataPipelineHealthPage({ notify }) {
  const [healthData, setHealthData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);

  const loadHealth = () => {
    setLoading(true);
    apiGet("/admin/pipeline-health")
      .then(setHealthData)
      .catch((e) => notify?.(e.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadHealth();
  }, []);

  const handleRebuildMining = async () => {
    setRebuilding(true);
    try {
      await apiPost("/dedup/run", {});
      notify?.("MinHash+LSH deduplication, author entity resolution, and PageRank completed.");
      loadHealth();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setRebuilding(false);
    }
  };

  const badgeClass = (status) => {
    if (status === "Healthy" || status === "Running") return "active";
    if (status === "Failed") return "blocked";
    return "neutral";
  };

  const m = healthData?.metrics || {};

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Data Pipeline &amp; Infrastructure Health</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Live connector, ingestion, PDF/OCR, BGE embedding, pgvector, and DuckDB status (secrets &amp; private paths hidden).
            </p>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn-secondary" disabled={rebuilding} onClick={handleRebuildMining}>
              {rebuilding ? "Rebuilding..." : "Rebuild Dedup & PageRank"}
            </button>
            <button type="button" className="btn-primary" disabled={loading} onClick={loadHealth}>
              {loading ? "Checking..." : "Refresh Health"}
            </button>
          </div>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(270px, 1fr))", gap: 12 }}>
          {(healthData?.subsystems || []).map((sub) => (
            <div key={sub.name} className="admin-kpi-card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <strong style={{ fontSize: 13.5 }}>{sub.name}</strong>
                <span className={`admin-status-pill ${badgeClass(sub.status)}`}>{sub.status}</span>
              </div>
              <div className="page-sub" style={{ fontSize: 12.2, marginTop: 4 }}>{sub.details}</div>
              {sub.last_sync && (
                <div className="page-sub" style={{ fontSize: 11.2, color: "var(--text-soft)", marginTop: 2 }}>
                  Last sync: {formatRelativeDate(sub.last_sync)}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Failed PDF Processing Jobs ({(healthData?.failed_documents || []).length})</h3>
          </div>
          {(healthData?.failed_documents || []).length === 0 ? (
            <p className="page-sub">Zero failed document processing jobs in PostgreSQL (`{m.processed_papers || 0}` processed cleanly).</p>
          ) : (
            <div className="admin-feed-list">
              {healthData.failed_documents.map((doc) => (
                <div key={doc.id} className="admin-feed-row">
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>#{doc.id} · {doc.title}</div>
                    <div className="page-sub" style={{ fontSize: 12 }}>{doc.processing_error}</div>
                  </div>
                  <span className="admin-status-pill blocked">Failed</span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Incremental Sync &amp; Manifest Warnings</h3>
          </div>
          {(healthData?.manifest_errors || []).length > 0 && (
            <div style={{ marginBottom: 10 }}>
              {healthData.manifest_errors.map((err, i) => (
                <div key={i} className="alert alert-error" style={{ padding: "8px 12px", fontSize: 12.2 }}>{err}</div>
              ))}
            </div>
          )}
          <div className="admin-feed-list">
            {(healthData?.recent_refreshes || []).length === 0 ? (
              <p className="page-sub">No recent incremental refresh runs logged in manifest.</p>
            ) : (
              healthData.recent_refreshes.map((r, idx) => (
                <div key={idx} className="admin-feed-row">
                  <div style={{ fontSize: 12.5 }}>
                    <strong>{String(r.timestamp || "Refresh").slice(0, 19).replace("T", " ")}</strong>
                    <div className="page-sub" style={{ fontSize: 11.8 }}>
                      New RSS: {r.rss_new ?? 0} · New arXiv PDFs: {r.arxiv_new ?? 0}
                    </div>
                  </div>
                  <span className="admin-status-pill active">Completed</span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
