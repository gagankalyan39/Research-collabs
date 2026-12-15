import React, { useEffect, useState } from "react";
import { apiGet } from "../../api";
import { AdminBarChart, AdminDonutChart } from "./AdminCharts";

export function PaperAnalyticsPage({ filters, notify }) {
  const [sortBy, setSortBy] = useState("saves");
  const [sourceFilter, setSourceFilter] = useState("");
  const [query, setQuery] = useState("");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [detail, setDetail] = useState(null);

  useEffect(() => {
    setLoading(true);
    const qs = new URLSearchParams({ sort_by: sortBy, limit: "35" });
    if (filters.department) qs.set("department", filters.department);
    if (filters.topic) qs.set("topic", filters.topic);
    if (sourceFilter) qs.set("source", sourceFilter);
    if (query.trim()) qs.set("q", query.trim());
    apiGet(`/analytics/papers?${qs.toString()}`)
      .then(setData)
      .catch((e) => notify?.(e.message))
      .finally(() => setLoading(false));
  }, [sortBy, sourceFilter, query, filters.department, filters.topic, filters.refreshKey]);

  const openPaperDetail = async (paperId) => {
    try {
      const res = await apiGet(`/analytics/papers/${paperId}`);
      setDetail(res);
    } catch (e) {
      notify?.(e.message);
    }
  };

  const src = data?.source_summary || {};
  const duck = data?.duckdb_paper_lakehouse || {};

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-kpi-grid">
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">University Library PDFs</span>
          <span className="admin-kpi-val gold">{src.university_library_papers ?? 0}</span>
          <span className="admin-kpi-sub">{src.indexed_papers ?? 0} total indexed PDFs</span>
        </div>
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">External Catalog Records</span>
          <span className="admin-kpi-val">{src.external_catalog_records ?? 0}</span>
          <span className="admin-kpi-sub">{src.ingested_external_pdfs ?? 0} ingested external PDFs</span>
        </div>
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">RSS Curated Articles</span>
          <span className="admin-kpi-val">{src.rss_articles ?? 0}</span>
          <span className="admin-kpi-sub">Indexed feed corpus</span>
        </div>
        <div className="admin-kpi-card">
          <span className="admin-kpi-label">Parquet Citation Graph</span>
          <span className="admin-kpi-val" style={{ color: "var(--teal)" }}>
            {duck.parquet_citations?.citation_edges?.toLocaleString() ?? "—"}
          </span>
          <span className="admin-kpi-sub">
            {duck.parquet_citations?.internal_edges ?? 0} internal DuckDB edges
          </span>
        </div>
      </div>

      <div className="admin-grid-2">
        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Research Publication Activity by Year</h3>
          </div>
          <AdminBarChart data={data?.by_year || []} labelKey="year" valueKey="count" />
        </div>

        <div className="admin-card">
          <div className="admin-card-head">
            <h3>Papers by Department</h3>
          </div>
          <AdminDonutChart data={data?.by_department || []} labelKey="department" valueKey="count" />
        </div>
      </div>

      <div className="admin-card">
        <div className="admin-card-head">
          <h3>Papers by Research Topic</h3>
        </div>
        <AdminBarChart data={data?.by_topic || []} labelKey="topic" valueKey="papers" color="#34d399" />
      </div>

      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Institutional Papers Leaderboard ({data?.total ?? 0})</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Click any paper row to inspect bibliographic metadata and recorded discussions.
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input
              className="input"
              style={{ width: 220 }}
              placeholder="Search title or abstract..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select className="select" style={{ width: 155 }} value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value)}>
              <option value="">All Sources</option>
              <option value="university_library">University Library</option>
              <option value="local">Uploaded PDFs</option>
              <option value="arxiv">arXiv</option>
              <option value="openalex">OpenAlex</option>
            </select>
          </div>
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 12 }}>
          {[
            { id: "saves", label: "Most Saved" },
            { id: "discussions", label: "Most Discussed" },
            { id: "views", label: "Most Viewed" },
            { id: "shares", label: "Most Shared" },
            { id: "citations", label: "Most Cited (PageRank)" },
            { id: "recent", label: "Recently Added" },
          ].map((s) => (
            <button
              key={s.id}
              type="button"
              className={`tab-chip ${sortBy === s.id ? "active" : ""}`}
              style={{ padding: "5px 12px", fontSize: 12 }}
              onClick={() => setSortBy(s.id)}
            >
              {s.label}
            </button>
          ))}
        </div>

        <div style={{ overflowX: "auto" }}>
          <table className="admin-table">
            <thead>
              <tr>
                <th>Paper Title</th>
                <th>Dept / Source</th>
                <th>Year</th>
                <th>Saves</th>
                <th>Discussions</th>
                <th>Views</th>
                <th>Shares</th>
                <th>Cited / PR</th>
              </tr>
            </thead>
            <tbody>
              {loading && !data ? (
                <tr><td colSpan={8} className="page-sub">Loading papers...</td></tr>
              ) : (data?.items || []).map((p) => (
                <tr key={p.paper_id} style={{ cursor: "pointer" }} onClick={() => openPaperDetail(p.paper_id)}>
                  <td style={{ maxWidth: 320 }}>
                    <div style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {p.title}
                    </div>
                    <div className="page-sub" style={{ fontSize: 11.5 }}>{p.visibility} · {p.page_count} pages</div>
                  </td>
                  <td>
                    <span className="tag-pill">{p.department}</span>{" "}
                    <span className="page-sub" style={{ fontSize: 11.5 }}>{p.source}</span>
                  </td>
                  <td>{p.published_year || "—"}</td>
                  <td><strong>{p.save_count}</strong></td>
                  <td>{p.discussion_count}</td>
                  <td>{p.view_count}</td>
                  <td>{p.share_count}</td>
                  <td>{p.citation_in_degree} ({Number(p.pagerank || 0).toFixed(3)})</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {detail && (
        <div className="admin-modal-backdrop" role="dialog" aria-modal="true" aria-label="Paper Bibliographic Inspector">
          <div className="admin-modal-card" style={{ width: "min(640px, 100%)", maxHeight: "88vh", overflowY: "auto" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
              <h3 style={{ margin: 0 }}>{detail.title}</h3>
              <button type="button" className="btn-ghost" onClick={() => setDetail(null)}>✕</button>
            </div>
            <div className="tag-row" style={{ marginTop: 10 }}>
              <span className="tag-pill">Source: {detail.source}</span>
              <span className="tag-pill">Year: {detail.published_year || "—"}</span>
              <span className="tag-pill">{detail.page_count} pages · {detail.chunk_count} chunks</span>
              <span className="tag-pill">Status: {detail.processing_status}</span>
              <span className="tag-pill">PageRank: {Number(detail.pagerank || 0).toFixed(4)} ({detail.citation_in_degree} cited-by)</span>
            </div>
            {detail.authors?.length > 0 && (
              <p className="page-sub" style={{ fontSize: 12.5, marginTop: 6 }}>
                <strong>Authors:</strong> {detail.authors.join(", ")}
              </p>
            )}
            <div style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: 12, color: "var(--text-muted)", margin: "6px 0 12px" }}>
              {detail.doi && <span>DOI: <code>{detail.doi}</code></span>}
              {detail.arxiv_id && <span>arXiv: <code>{detail.arxiv_id}</code></span>}
              {detail.openalex_id && <span>OpenAlex: <code>{detail.openalex_id}</code></span>}
            </div>
            {detail.abstract && (
              <p style={{ fontSize: 13, lineHeight: 1.55, color: "#d4d4d8", background: "var(--surface)", padding: 12, borderRadius: 10 }}>
                {detail.abstract}
              </p>
            )}
            {detail.discussions?.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="field-label">Linked Discussions ({detail.discussions.length})</div>
                <div className="admin-feed-list" style={{ maxHeight: 160 }}>
                  {detail.discussions.map((d) => (
                    <div key={d.id} className="admin-feed-row">
                      <span style={{ fontSize: 12.5 }}>{d.title}</span>
                      <span className="tag-pill">{d.department} · {d.upvotes} votes</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
