import React, { useEffect, useState } from "react";
import { apiGet } from "../../api";
import { SettingsView } from "../SettingsView";
import { CollaborationNetworkPage } from "./CollaborationNetworkPage";
import { DepartmentAnalyticsPage } from "./DepartmentAnalyticsPage";
import { EvaluationBenchmarksPage } from "./EvaluationBenchmarksPage";
import { MemberAndModerationPage } from "./MemberAndModerationPage";
import { DataPipelineHealthPage, MonitoringAlertsPage } from "./MonitoringAndPipelinePages";
import { OverviewAndDrilldown } from "./OverviewAndDrilldown";
import { PaperAnalyticsPage } from "./PaperAnalyticsPage";
import { ResearchTrendsPage } from "./ResearchTrendsPage";

export const ADMIN_SIDEBAR_SECTIONS = [
  { id: "overview", num: "1", label: "Institutional Overview" },
  { id: "departments", num: "2", label: "Department Analytics" },
  { id: "trends", num: "3", label: "Research Trends" },
  { id: "network", num: "4", label: "Collaboration Network" },
  { id: "papers", num: "5", label: "Research Paper Analytics" },
  { id: "members", num: "6", label: "Member Management" },
  { id: "alerts", num: "7", label: "Monitoring & Alerts" },
  { id: "pipeline", num: "8", label: "Data Pipeline Health" },
  { id: "evaluation", num: "9", label: "Evaluation & Benchmarks" },
  { id: "settings", num: "10", label: "Admin Settings" },
];

const DEPARTMENTS = ["CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"];

export function AdminDashboardShell({
  user,
  activeSection = "overview",
  onSelectSection,
  onUserUpdated,
  notify,
}) {
  const isAdmin = String(user?.role || "").toLowerCase() === "admin";
  const [section, setSection] = useState(activeSection || "overview");

  // Persistent Global Filters
  const [dateRange, setDateRange] = useState("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [department, setDepartment] = useState("");
  const [topic, setTopic] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);

  // Core Shared Data + Drill-Down State
  const [dashData, setDashData] = useState(null);
  const [drill, setDrill] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [loading, setLoading] = useState(false);
  const [drillLoading, setDrillLoading] = useState(false);
  const [error, setError] = useState("");

  // Drill-down path preserved across navigations
  const [drillDept, setDrillDept] = useState(null);
  const [drillTopic, setDrillTopic] = useState(null);
  const [drillMemberId, setDrillMemberId] = useState(null);

  useEffect(() => {
    if (activeSection && ADMIN_SIDEBAR_SECTIONS.some((s) => s.id === activeSection)) {
      setSection(activeSection);
    }
  }, [activeSection]);

  const navigateSection = (id) => {
    setSection(id);
    onSelectSection?.(id);
  };

  const loadCoreDashboard = async () => {
    if (!isAdmin) return;
    setLoading(true);
    setError("");
    try {
      const qs = new URLSearchParams();
      if (dateRange) qs.set("date_range", dateRange);
      if (dateRange === "custom" && dateFrom) qs.set("date_from", dateFrom);
      if (dateRange === "custom" && dateTo) qs.set("date_to", dateTo);
      if (department) qs.set("department", department);
      if (topic.trim()) qs.set("topic", topic.trim());
      if (drillMemberId) qs.set("member_id", String(drillMemberId));

      const [res, alertRows, auditRes] = await Promise.all([
        apiGet(`/analytics/dashboard?${qs.toString()}`),
        apiGet("/admin/monitoring/alerts?limit=120").catch(() => []),
        apiGet("/admin/audit-logs?limit=50").catch(() => ({ items: [] })),
      ]);
      setDashData(res);
      setDrill(res.drilldown || null);
      setAlerts(Array.isArray(alertRows) ? alertRows : []);
      setAuditLogs(Array.isArray(auditRes?.items) ? auditRes.items : []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isAdmin) loadCoreDashboard();
  }, [isAdmin, dateRange, dateFrom, dateTo, department, topic, refreshKey]);

  const handleDrilldown = async (nextDept = null, nextTopic = null, nextMember = null) => {
    setDrillDept(nextDept);
    setDrillTopic(nextTopic);
    setDrillMemberId(nextMember);
    setDrillLoading(true);
    try {
      const qs = new URLSearchParams();
      if (nextDept) qs.set("department", nextDept);
      if (nextTopic) qs.set("topic", nextTopic);
      if (nextMember) qs.set("member_id", String(nextMember));
      if (dateRange) qs.set("date_range", dateRange);
      if (dateRange === "custom" && dateFrom) qs.set("date_from", dateFrom);
      if (dateRange === "custom" && dateTo) qs.set("date_to", dateTo);
      const res = await apiGet(`/analytics/drilldown?${qs.toString()}`);
      setDrill(res);
    } catch (e) {
      notify?.(e.message);
    } finally {
      setDrillLoading(false);
    }
  };

  if (!isAdmin) {
    return (
      <div className="page-container">
        <div className="card">
          <h2 style={{ marginTop: 0 }}>HTTP 403 — Institutional Admin Access Required</h2>
          <p className="page-sub">
            The Institutional Analytics &amp; Administration Dashboard is accessible exclusively to authenticated accounts with the <strong>admin</strong> role.
          </p>
        </div>
      </div>
    );
  }

  const dbExplorerUrl =
    typeof window !== "undefined"
      ? `${window.location.protocol}//${window.location.hostname}:8502`
      : "http://localhost:8502";

  const openAlertsCount = alerts.filter((a) => a.status === "open").length;
  const activePageMeta = ADMIN_SIDEBAR_SECTIONS.find((s) => s.id === section) || ADMIN_SIDEBAR_SECTIONS[0];
  const filtersObj = {
    dateRange,
    dateFrom: dateRange === "custom" ? dateFrom : "",
    dateTo: dateRange === "custom" ? dateTo : "",
    department,
    topic: topic.trim(),
    refreshKey,
  };
  const topTopicsList = (dashData?.top_topics || []).map((t) => t.topic);

  return (
    <div className="admin-workspace-layout">
      {/* 14. Admin Sidebar Navigation (10 explicit sections) */}
      <aside className="admin-sidebar" aria-label="Admin Navigation Sidebar">
        <div className="admin-sidebar-caption">Admin Intelligence</div>
        <nav className="admin-sidebar-nav">
          {ADMIN_SIDEBAR_SECTIONS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`admin-sidebar-link ${section === item.id ? "active" : ""}`}
              onClick={() => navigateSection(item.id)}
            >
              <span className="admin-sidebar-num">{item.num}.</span>
              <span className="truncate">{item.label}</span>
              {item.id === "alerts" && openAlertsCount > 0 && (
                <span className="admin-seg-count warn" style={{ marginLeft: "auto" }}>{openAlertsCount}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="admin-sidebar-footer">
          <a href={dbExplorerUrl} target="_blank" rel="noopener noreferrer" className="btn-secondary" style={{ width: "100%", textAlign: "center", display: "block" }}>
            PostgreSQL FK Explorer ↗
          </a>
        </div>
      </aside>

      {/* Main Content Area */}
      <section className="admin-main-content">
        <div className="admin-header">
          <div>
            <h1>{activePageMeta.label}</h1>
            <p className="page-sub">
              Research Commons for XYZ University · Institutional Analytics &amp; Governance
            </p>
          </div>
          <div className="admin-header-actions">
            <button
              type="button"
              className="btn-primary"
              disabled={loading}
              onClick={() => setRefreshKey((k) => k + 1)}
            >
              {loading ? "Refreshing..." : "⟳ Refresh"}
            </button>
          </div>
        </div>

        {/* Global Date Range + Department + Research Topic Filters */}
        {section !== "settings" && section !== "pipeline" && section !== "evaluation" && (
          <div className="admin-filterbar">
            <div className="admin-filter-group">
              <label className="field-label" style={{ marginTop: 0 }}>Date Range</label>
              <select
                className="select"
                value={dateRange}
                onChange={(e) => setDateRange(e.target.value)}
                aria-label="Date range filter"
              >
                <option value="all">All Time</option>
                <option value="7d">Last 7 days</option>
                <option value="30d">Last 30 days</option>
                <option value="90d">Last 90 days</option>
                <option value="6m">Last 6 months</option>
                <option value="12m">Last 12 months</option>
                <option value="custom">Custom date range</option>
              </select>
            </div>

            {dateRange === "custom" && (
              <>
                <div className="admin-filter-group">
                  <label className="field-label" style={{ marginTop: 0 }}>From</label>
                  <input type="date" className="input" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
                </div>
                <div className="admin-filter-group">
                  <label className="field-label" style={{ marginTop: 0 }}>To</label>
                  <input type="date" className="input" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
                </div>
              </>
            )}

            <div className="admin-filter-group">
              <label className="field-label" style={{ marginTop: 0 }}>Department</label>
              <select
                className="select"
                value={department}
                onChange={(e) => setDepartment(e.target.value)}
                aria-label="Department filter"
              >
                <option value="">All Departments</option>
                {DEPARTMENTS.map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            </div>

            <div className="admin-filter-group" style={{ minWidth: 200 }}>
              <label className="field-label" style={{ marginTop: 0 }}>Research Topic</label>
              <input
                className="input"
                list="admin-topic-suggestions"
                placeholder="Any topic (e.g. retrieval)"
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
              />
              <datalist id="admin-topic-suggestions">
                {topTopicsList.map((t) => <option key={t} value={t} />)}
              </datalist>
            </div>

            {(dateRange !== "all" || department || topic) && (
              <button
                type="button"
                className="btn-ghost"
                style={{ alignSelf: "flex-end", marginBottom: 3 }}
                onClick={() => {
                  setDateRange("all");
                  setDateFrom("");
                  setDateTo("");
                  setDepartment("");
                  setTopic("");
                }}
              >
                Reset Filters
              </button>
            )}
          </div>
        )}

        {error && <div className="alert alert-error">{error}</div>}

        {section === "overview" && (
          <OverviewAndDrilldown
            data={dashData}
            loading={loading}
            drill={drill}
            drillLoading={drillLoading}
            selDept={drillDept}
            selTopic={drillTopic}
            selMemberId={drillMemberId}
            onDrilldown={handleDrilldown}
            onNavigateSection={navigateSection}
            auditLogs={auditLogs}
          />
        )}

        {section === "departments" && (
          <DepartmentAnalyticsPage
            filters={filtersObj}
            selectedDept={department || null}
            onSelectDept={(d) => setDepartment(d || "")}
            notify={notify}
          />
        )}

        {section === "trends" && (
          <ResearchTrendsPage filters={filtersObj} notify={notify} />
        )}

        {section === "network" && (
          <CollaborationNetworkPage filters={filtersObj} notify={notify} />
        )}

        {section === "papers" && (
          <PaperAnalyticsPage filters={filtersObj} notify={notify} />
        )}

        {section === "members" && (
          <MemberAndModerationPage
            user={user}
            allUsers={dashData?.live_platform_state?.registered_users || []}
            auditLogs={auditLogs}
            filters={filtersObj}
            onReload={loadCoreDashboard}
            notify={notify}
          />
        )}

        {section === "alerts" && (
          <MonitoringAlertsPage
            alerts={alerts}
            onAlertsUpdated={setAlerts}
            notify={notify}
          />
        )}

        {section === "pipeline" && (
          <DataPipelineHealthPage notify={notify} />
        )}

        {section === "evaluation" && (
          <EvaluationBenchmarksPage notify={notify} />
        )}

        {section === "settings" && (
          <SettingsView
            user={user}
            onOpenMyProfile={null}
            onUserUpdated={onUserUpdated}
            notify={notify}
          />
        )}
      </section>
    </div>
  );
}
