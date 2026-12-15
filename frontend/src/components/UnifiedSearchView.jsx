import React, { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, formatRelativeDate } from "../api";

const DEPTS = ["", "CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"];
const SOURCES = ["", "openalex", "arxiv", "semantic_scholar", "university_library", "rss"];
const EXTERNAL_PROVIDERS = [
  { id: "", label: "All External (OpenAlex + arXiv + S2 + RSS)" },
  { id: "openalex", label: "OpenAlex" },
  { id: "arxiv", label: "arXiv" },
  { id: "semantic_scholar", label: "Semantic Scholar" },
  { id: "rss", label: "RSS & Feeds" },
];
const CONTENT_TYPES = [
  { id: "", label: "All 4 Panels" },
  { id: "external", label: "External Papers & Articles" },
  { id: "library", label: "XYZ University Library" },
  { id: "researchers", label: "Researchers" },
  { id: "posts", label: "Posts & Discussions" },
];

export function UnifiedSearchView({
  onOpenPaper,
  onAskPaper,
  onOpenResearcher,
  onOpenFullProfile,
  onOpenPost,
  onStartMessage,
  onShareItem,
  notify,
}) {
  const [searchTab, setSearchTab] = useState("unified"); // unified | external_live
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [department, setDepartment] = useState("");
  const [source, setSource] = useState("");
  const [contentType, setContentType] = useState("");
  const [authorFilter, setAuthorFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [limit] = useState(12);

  const [results, setResults] = useState(null);
  const [extLiveResults, setExtLiveResults] = useState(null);
  const [loading, setLoading] = useState(false);
  const [savingKey, setSavingKey] = useState("");
  const [savedKeys, setSavedKeys] = useState(() => new Set());
  const [error, setError] = useState("");
  const [history, setHistory] = useState([]);
  const [authors, setAuthors] = useState([]);
  const [authorsLoading, setAuthorsLoading] = useState(false);
  const [showAuthors, setShowAuthors] = useState(false);

  const loadHistory = async () => {
    try {
      const rows = await apiGet("/search/history?limit=8");
      setHistory(Array.isArray(rows) ? rows : []);
    } catch {
      setHistory([]);
    }
  };

  const runSearch = async ({
    tab = searchTab,
    q = query,
    m = mode,
    dept = department,
    src = source,
    ctype = contentType,
    auth = authorFilter,
    df = dateFrom,
    dt = dateTo,
    off = 0,
    recordHistory = true,
    refresh = false,
  } = {}) => {
    setLoading(true);
    setError("");
    setOffset(off);
    try {
      if (tab === "external_live") {
        const eqs = new URLSearchParams({
          q: q.trim(),
          limit: String(limit),
          offset: String(off),
          refresh: String(refresh),
        });
        if (src) eqs.set("source", src);
        if (dept) eqs.set("department", dept);
        if (auth.trim()) eqs.set("author", auth.trim());
        if (df) {
          if (/^\d{4}$/.test(df.trim())) eqs.set("year_from", df.trim());
          else eqs.set("date_from", df.trim());
        }
        if (dt) {
          if (/^\d{4}$/.test(dt.trim())) eqs.set("year_to", dt.trim());
          else eqs.set("date_to", dt.trim());
        }
        const data = await apiGet(`/search/external?${eqs.toString()}`);
        setExtLiveResults(data);
        return;
      }

      const qs = new URLSearchParams({
        q: q.trim(),
        mode: m,
        limit: String(limit),
        offset: String(off),
        record_history: String(recordHistory && Boolean(q.trim())),
      });
      if (dept) qs.set("department", dept);
      if (src) qs.set("source", src);
      if (ctype) qs.set("content_type", ctype);
      if (df) qs.set("date_from", df);
      if (dt) qs.set("date_to", dt);

      const data = await apiGet(`/search/unified?${qs.toString()}`);
      setResults(data);
      if (recordHistory && q.trim()) loadHistory();

      if (showAuthors || q.trim()) {
        setAuthorsLoading(true);
        const aqs = new URLSearchParams({ limit: "12" });
        if (q.trim()) aqs.set("q", q.trim());
        apiGet(`/entities/authors?${aqs.toString()}`)
          .then((arows) => setAuthors(Array.isArray(arows) ? arows : []))
          .catch(() => setAuthors([]))
          .finally(() => setAuthorsLoading(false));
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadHistory();
    runSearch({ tab: "unified", q: "", recordHistory: false });
  }, []);

  const handleSaveExternal = async (item, downloadPdf = false) => {
    const key = item.record_id || item.doi || item.arxiv_id || item.title;
    setSavingKey(key);
    try {
      const res = await apiPost("/library/save-external", {
        title: item.title,
        authors: item.authors || [],
        abstract: item.abstract || null,
        source: item.source || "openalex",
        source_url: item.url || item.source_url || null,
        open_access_pdf_url: item.open_access_pdf_url || null,
        doi: item.doi || null,
        arxiv_id: item.arxiv_id || null,
        openalex_id: item.openalex_id || null,
        semantic_scholar_id: item.semantic_scholar_id || null,
        venue: item.venue || null,
        department: item.department || null,
        published_year: item.published_year || null,
        download_pdf: downloadPdf,
      });
      setSavedKeys((prev) => new Set(prev).add(key));
      notify?.(
        res.pdf_downloaded
          ? `Saved & ingested PDF "${item.title}" into XYZ University Library!`
          : res.pdf_warning
          ? `Saved citation "${item.title}" (${res.pdf_warning})`
          : `Saved "${item.title}" to your XYZ University Research Library!`
      );
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSavingKey("");
    }
  };

  const handleFollowToggle = async (m) => {
    try {
      const res = m.is_following
        ? await apiDelete(`/researchers/${m.id}/follow`)
        : await apiPost(`/researchers/${m.id}/follow`);
      setResults((prev) => {
        if (!prev?.panels?.researchers) return prev;
        return {
          ...prev,
          panels: {
            ...prev.panels,
            researchers: {
              ...prev.panels.researchers,
              items: prev.panels.researchers.items.map((r) =>
                r.id === m.id ? { ...r, is_following: res.following, followers_count: res.followers_count } : r
              ),
            },
          },
        };
      });
      notify?.(res.following ? `Following ${m.name}` : `Unfollowed ${m.name}`);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const panels = results?.panels || {};
  const external = panels.external || { total: 0, merged_duplicates_hidden: 0, items: [] };
  const library = panels.library || { total: 0, items: [] };
  const researchers = panels.researchers || { total: 0, items: [] };
  const posts = panels.posts || { total: 0, items: [] };

  const renderExternalCard = (item) => {
    const key = item.record_id || item.doi || item.arxiv_id || item.title;
    const isSaved = Boolean(item.already_in_library || savedKeys.has(key));
    return (
      <article key={key} className="card" style={{ background: "var(--surface-2)", padding: 13 }}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 6, flexWrap: "wrap", marginBottom: 4 }}>
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
            {(item.merged_sources || [item.source]).map((src, i) => (
              <span key={i} className="tag-pill" style={{ fontSize: 11 }}>{src}</span>
            ))}
            {item.duplicate_count > 1 && (
              <span className="why-pill" style={{ marginBottom: 0 }}>
                Merged {item.duplicate_count} sources
              </span>
            )}
            {isSaved && (
              <span className="tag-pill" style={{ fontSize: 11, borderColor: "var(--teal)", color: "var(--teal)" }}>
                ✓ In XYZ University Library
              </span>
            )}
          </div>
          <span className="page-sub" style={{ fontSize: 11.5 }}>
            Score {item.relevance_score ?? 0}
            {item.citation_count > 0 ? ` · ${item.citation_count} citations` : ""}
          </span>
        </div>

        <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 4 }}>{item.title}</div>
        <div className="page-sub" style={{ fontSize: 12, marginBottom: 6 }}>
          {(item.authors || []).slice(0, 4).join(", ") || "External author"}
          {item.venue ? ` · ${item.venue}` : ""}
          {item.published_year ? ` · ${item.published_year}` : ""}
          {item.doi ? ` · DOI: ${item.doi}` : ""}
          {item.arxiv_id ? ` · arXiv: ${item.arxiv_id}` : ""}
        </div>

        {item.abstract && (
          <p className="page-sub" style={{ fontSize: 12.2, margin: "0 0 10px" }}>
            {item.abstract.slice(0, 220)}{item.abstract.length > 220 ? "..." : ""}
          </p>
        )}

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn-primary"
            style={{ padding: "5px 10px", fontSize: 12 }}
            disabled={savingKey === key}
            onClick={() => handleSaveExternal(item, false)}
          >
            {savingKey === key ? "Saving..." : isSaved ? "🔖 Saved to Library" : "🔖 Save to Library"}
          </button>
          {item.open_access_pdf_url && (
            <>
              <a
                href={item.open_access_pdf_url}
                target="_blank"
                rel="noopener noreferrer"
                className="btn-secondary"
                style={{ padding: "5px 10px", fontSize: 12 }}
              >
                Open-Access PDF ↗
              </a>
              {!item.library_paper_id && (
                <button
                  type="button"
                  className="btn-ghost"
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  disabled={savingKey === key}
                  onClick={() => handleSaveExternal(item, true)}
                >
                  ⬇ Save &amp; Index PDF
                </button>
              )}
            </>
          )}
          {item.url && (
            <a href={item.url} target="_blank" rel="noopener noreferrer" className="btn-ghost" style={{ padding: "5px 10px", fontSize: 12 }}>
              Source ↗
            </a>
          )}
          {item.library_paper_id && (
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "5px 10px", fontSize: 12 }}
              onClick={() => onOpenPaper?.(item.library_paper_id)}
            >
              Open in Library
            </button>
          )}
          <button
            type="button"
            className="btn-ghost"
            style={{ padding: "5px 10px", fontSize: 12 }}
            onClick={() =>
              onShareItem?.({
                content_type: "external_paper",
                content_id: key,
                title: item.title,
                subtitle: `${(item.authors || []).slice(0, 3).join(", ")} (${item.published_year || "n/a"})`,
                url: item.open_access_pdf_url || item.url,
                doi: item.doi,
                arxiv_id: item.arxiv_id,
                source: (item.merged_sources || [item.source]).join(", "),
                authors: item.authors || [],
              })
            }
          >
            ↗ Share
          </button>
        </div>
      </article>
    );
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Unified Academic &amp; Live Scholarly Search</h1>
          <p className="page-sub">
            Search live outside the library (OpenAlex, arXiv, Semantic Scholar) alongside XYZ University Library PDFs, Researchers, and Campus Discussions.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            type="button"
            className={`tab-chip ${searchTab === "unified" ? "active" : ""}`}
            onClick={() => {
              setSearchTab("unified");
              runSearch({ tab: "unified", off: 0, recordHistory: false });
            }}
          >
            All 4 Unified Panels
          </button>
          <button
            type="button"
            className={`tab-chip ${searchTab === "external_live" ? "active" : ""}`}
            onClick={() => {
              setSearchTab("external_live");
              runSearch({ tab: "external_live", off: 0, recordHistory: false });
            }}
          >
            Live External Literature
          </button>
          {searchTab === "unified" && (
            <button type="button" className="btn-secondary" onClick={() => setShowAuthors((v) => !v)}>
              {showAuthors ? "Hide Author Entities" : `Author Entities (${authors.length})`}
            </button>
          )}
        </div>
      </div>

      {/* Prominent Search Box + Filters */}
      <div className="card" style={{ marginBottom: 18 }}>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            runSearch({ off: 0 });
          }}
          style={{ display: "flex", gap: 10, flexWrap: "wrap" }}
        >
          <input
            className="input"
            style={{ flex: 1, minWidth: 260, fontSize: 15, padding: "11px 14px" }}
            placeholder="Search any research topic (e.g., Retrieval-Augmented Generation, Diffusion models for robotics, Federated learning)..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Unified search query"
          />
          <button type="submit" className="btn-primary" disabled={loading} style={{ padding: "10px 20px" }}>
            {loading ? "Searching..." : searchTab === "external_live" ? "Search OpenAlex · arXiv · S2" : "Search All 4 Panels"}
          </button>
          {searchTab === "external_live" && (
            <button
              type="button"
              className="btn-secondary"
              disabled={loading || !query.trim()}
              onClick={() => runSearch({ off: 0, refresh: true })}
              title="Bypass short-term cache and query OpenAlex/arXiv/Semantic Scholar fresh"
            >
              ↻ Refresh Live
            </button>
          )}
          {query && (
            <button
              type="button"
              className="btn-ghost"
              onClick={() => {
                setQuery("");
                runSearch({ q: "", off: 0, recordHistory: false });
              }}
            >
              Clear
            </button>
          )}
        </form>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 12, alignItems: "center" }}>
          {searchTab === "unified" ? (
            <div style={{ display: "flex", gap: 4 }}>
              {[
                { id: "hybrid", label: "Hybrid + PageRank" },
                { id: "keyword", label: "Keyword + FTS" },
                { id: "semantic", label: "Semantic (pgvector)" },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  className={`tab-chip ${mode === m.id ? "active" : ""}`}
                  onClick={() => {
                    setMode(m.id);
                    runSearch({ m: m.id, off: 0, recordHistory: false });
                  }}
                >
                  {m.label}
                </button>
              ))}
            </div>
          ) : (
            <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
              {EXTERNAL_PROVIDERS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`tab-chip ${source === p.id ? "active" : ""}`}
                  onClick={() => {
                    setSource(p.id);
                    runSearch({ tab: "external_live", src: p.id, off: 0, recordHistory: false });
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>
          )}

          {searchTab === "external_live" && (
            <input
              className="input"
              style={{ width: 175 }}
              placeholder="Filter by author..."
              value={authorFilter}
              onChange={(e) => setAuthorFilter(e.target.value)}
            />
          )}

          <select
            className="select"
            style={{ width: 135 }}
            value={department}
            onChange={(e) => {
              setDepartment(e.target.value);
              runSearch({ dept: e.target.value, off: 0, recordHistory: false });
            }}
          >
            <option value="">All Depts</option>
            {DEPTS.filter(Boolean).map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>

          {searchTab === "unified" && (
            <>
              <select
                className="select"
                style={{ width: 150 }}
                value={source}
                onChange={(e) => {
                  setSource(e.target.value);
                  runSearch({ src: e.target.value, off: 0, recordHistory: false });
                }}
              >
                <option value="">All Sources</option>
                {SOURCES.filter(Boolean).map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>

              <select
                className="select"
                style={{ width: 175 }}
                value={contentType}
                onChange={(e) => {
                  setContentType(e.target.value);
                  runSearch({ ctype: e.target.value, off: 0, recordHistory: false });
                }}
              >
                {CONTENT_TYPES.map((ct) => (
                  <option key={ct.id} value={ct.id}>{ct.label}</option>
                ))}
              </select>
            </>
          )}

          <input
            className="input"
            style={{ width: 105 }}
            placeholder="From YYYY"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            maxLength={10}
          />
          <input
            className="input"
            style={{ width: 105 }}
            placeholder="To YYYY"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            maxLength={10}
          />
        </div>

        {history.length > 0 && (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginTop: 10 }}>
            <span className="page-sub" style={{ fontSize: 12 }}>Recent:</span>
            {history.slice(0, 6).map((h) => (
              <button
                key={h.id}
                type="button"
                className="tag-pill"
                style={{ cursor: "pointer" }}
                onClick={() => {
                  setQuery(h.query);
                  runSearch({ q: h.query, off: 0, recordHistory: false });
                }}
              >
                ↺ {h.query}
              </button>
            ))}
          </div>
        )}
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {/* LIVE EXTERNAL DEDICATED VIEW */}
      {searchTab === "external_live" ? (
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, borderBottom: "1px solid var(--border)", paddingBottom: 10 }}>
            <div>
              <h3 style={{ margin: 0 }}>External Scholarly Research Papers (OpenAlex · arXiv · Semantic Scholar · RSS)</h3>
              <div className="page-sub" style={{ fontSize: 12 }}>
                {extLiveResults?.cached ? "Served from short-term cache · " : "Queried live · "}
                {extLiveResults?.merged_duplicates_hidden > 0
                  ? `${extLiveResults.merged_duplicates_hidden} cross-source duplicate(s) merged`
                  : "Deduplicated by DOI / arXiv / OpenAlex / Title"}
              </div>
            </div>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {Object.entries(extLiveResults?.provider_status || {}).map(([prov, st]) => (
                <span
                  key={prov}
                  className="tag-pill"
                  style={{
                    fontSize: 11,
                    borderColor: st.status === "ok" ? "var(--teal)" : "var(--gold)",
                  }}
                >
                  {prov}: {st.status === "ok" ? `${st.count} hits` : st.status}
                </span>
              ))}
              <span className="tag-pill">{extLiveResults?.total || 0} total</span>
            </div>
          </div>

          {(extLiveResults?.warnings || []).map((w, i) => (
            <div key={i} className="alert" style={{ background: "rgba(226, 179, 59, 0.12)", borderColor: "var(--gold)", margin: 0 }}>
              {w}
            </div>
          ))}

          {loading ? (
            <p className="page-sub">Querying OpenAlex, arXiv, and Semantic Scholar concurrently...</p>
          ) : (extLiveResults?.items || []).length === 0 ? (
            <p className="page-sub">
              {query.trim()
                ? "No external papers matched your query and filters."
                : "Enter a research topic above (e.g., Retrieval-Augmented Generation or AI in healthcare) to search external scholarly APIs live."}
            </p>
          ) : (
            <div style={{ display: "grid", gap: 12 }}>
              {(extLiveResults?.items || []).map(renderExternalCard)}
            </div>
          )}

          {extLiveResults && (
            <div style={{ display: "flex", justifyContent: "center", gap: 12, marginTop: 8 }}>
              <button
                type="button"
                className="btn-secondary"
                disabled={loading || offset === 0}
                onClick={() => runSearch({ tab: "external_live", off: Math.max(0, offset - limit), recordHistory: false })}
              >
                ‹ Previous
              </button>
              <span className="tag-pill" style={{ alignSelf: "center" }}>
                Page {Math.floor(offset / limit) + 1}
              </span>
              <button
                type="button"
                className="btn-secondary"
                disabled={loading || (extLiveResults.total || 0) <= offset + limit}
                onClick={() => runSearch({ tab: "external_live", off: offset + limit, recordHistory: false })}
              >
                Next ›
              </button>
            </div>
          )}
        </div>
      ) : (
        <>
          {showAuthors && (
            <div className="card" style={{ marginBottom: 16 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <h3 style={{ margin: 0, fontSize: 15.5 }}>Author Entity Resolution &amp; Spelling Variants</h3>
                <span className="page-sub" style={{ fontSize: 12 }}>Name variants linked without false merges</span>
              </div>
              {authorsLoading ? (
                <p className="page-sub">Resolving authors...</p>
              ) : authors.length === 0 ? (
                <p className="page-sub">No matching resolved author clusters.</p>
              ) : (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 10 }}>
                  {authors.map((a) => (
                    <div key={a.entity_id} className="card" style={{ background: "var(--bg)", padding: 10 }}>
                      <div style={{ fontWeight: 700 }}>{a.canonical_name}</div>
                      <div className="page-sub" style={{ fontSize: 11.8 }}>
                        {a.mention_count} mentions · Depts: {(a.departments || []).join(", ") || "Multi"}
                      </div>
                      <div className="tag-row" style={{ marginTop: 6, marginBottom: 0 }}>
                        {(a.variant_names || []).slice(0, 4).map((v, i) => (
                          <span key={i} className="tag-pill" style={{ fontSize: 11 }}>{v}</span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* FOUR SEPARATED RESULT PANELS */}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(460px, 1fr))", gap: 16 }}>
            {/* PANEL 1: External Research Papers & Articles */}
            <section className="card" aria-label="External Papers and Articles" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border)", paddingBottom: 8 }}>
                <div>
                  <h3 style={{ margin: 0 }}>1. External Research Papers</h3>
                  <div className="page-sub" style={{ fontSize: 12 }}>
                    Live OpenAlex, arXiv, Semantic Scholar &amp; RSS ·{" "}
                    {external.merged_duplicates_hidden > 0
                      ? `${external.merged_duplicates_hidden} duplicate(s) merged`
                      : "Deduplicated"}
                  </div>
                </div>
                <span className="tag-pill">{external.total} results</span>
              </div>

              {(external.warnings || []).map((w, i) => (
                <div key={i} className="alert" style={{ margin: 0, padding: "6px 10px", fontSize: 12 }}>{w}</div>
              ))}

              {loading ? (
                <p className="page-sub">Searching external scholarly records...</p>
              ) : external.items.length === 0 ? (
                <p className="page-sub">No matching external scholarly records found for your filters.</p>
              ) : (
                external.items.map(renderExternalCard)
              )}
            </section>

            {/* PANEL 2: XYZ University Library */}
            <section className="card" aria-label="XYZ University Library" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border)", paddingBottom: 8 }}>
                <div>
                  <h3 style={{ margin: 0 }}>2. XYZ University Library</h3>
                  <div className="page-sub" style={{ fontSize: 12 }}>ACL-scoped campus papers, uploads &amp; indexed PDFs</div>
                </div>
                <span className="tag-pill">{library.total} results</span>
              </div>

              {loading ? (
                <p className="page-sub">Searching XYZ University Library &amp; vector index...</p>
              ) : library.items.length === 0 ? (
                <p className="page-sub">No accessible library papers matched your query.</p>
              ) : (
                library.items.map((item) => (
                  <article key={item.paper_id} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 6, flexWrap: "wrap", marginBottom: 4 }}>
                      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                        {(item.merged_sources || [item.source]).map((s, i) => (
                          <span key={i} className="tag-pill" style={{ fontSize: 11 }}>{s}</span>
                        ))}
                        <span className="tag-pill" style={{ fontSize: 11 }}>🔖 {item.save_count || 0} saves</span>
                      </div>
                      <span className="page-sub" style={{ fontSize: 11.5 }}>
                        Score {item.relevance_score} · PR {Number(item.pagerank || 0).toFixed(4)}
                      </span>
                    </div>
                    <button type="button" className="post-title" style={{ fontSize: 14.5, margin: "0 0 4px" }} onClick={() => onOpenPaper?.(item.paper_id)}>
                      {item.title}
                    </button>
                    <div className="page-sub" style={{ fontSize: 12, marginBottom: 6 }}>
                      {(item.authors || []).slice(0, 3).join(", ") || "Authors n/a"}
                      {item.published_year ? ` · ${item.published_year}` : ""} · {item.page_count || 0} pages
                    </div>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button type="button" className="btn-secondary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => onOpenPaper?.(item.paper_id)}>
                        Open PDF ↗
                      </button>
                      <button type="button" className="btn-primary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => onAskPaper?.(item.paper_id)}>
                        Ask AI ✦
                      </button>
                      <button
                        type="button"
                        className="btn-ghost"
                        style={{ padding: "5px 10px", fontSize: 12 }}
                        onClick={() =>
                          onShareItem?.({
                            content_type: "paper",
                            content_id: String(item.paper_id),
                            paper_id: item.paper_id,
                            visibility: item.visibility || "public",
                            title: item.title,
                            subtitle: (item.authors || []).slice(0, 3).join(", "),
                            source: item.source,
                          })
                        }
                      >
                        ↗ Share
                      </button>
                    </div>
                  </article>
                ))
              )}
            </section>

            {/* PANEL 3: University Researchers */}
            <section className="card" aria-label="Researchers" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border)", paddingBottom: 8 }}>
                <div>
                  <h3 style={{ margin: 0 }}>3. Researchers</h3>
                  <div className="page-sub" style={{ fontSize: 12 }}>Students, faculty &amp; collaborators across departments</div>
                </div>
                <span className="tag-pill">{researchers.total} results</span>
              </div>

              {loading ? (
                <p className="page-sub">Matching university researchers...</p>
              ) : researchers.items.length === 0 ? (
                <p className="page-sub">No matching researchers found.</p>
              ) : (
                researchers.items.map((m) => (
                  <article key={m.id} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                      <div>
                        <button
                          type="button"
                          className="post-author-btn"
                          style={{ fontSize: 14.5 }}
                          onClick={() => (onOpenFullProfile ? onOpenFullProfile(m.user_id || String(m.id)) : onOpenResearcher?.(m.id))}
                        >
                          {m.name}
                        </button>
                        <div className="page-sub" style={{ fontSize: 12 }}>
                          {m.department} · {m.role} · {m.followers_count} followers · {m.posts_count} posts
                        </div>
                      </div>
                      {!m.is_self && (
                        <div style={{ display: "flex", gap: 6 }}>
                          <button
                            type="button"
                            className={m.is_following ? "btn-secondary" : "btn-primary"}
                            style={{ padding: "5px 10px", fontSize: 12 }}
                            onClick={() => handleFollowToggle(m)}
                          >
                            {m.is_following ? "Following" : "Follow"}
                          </button>
                          {m.user_id && (
                            <button
                              type="button"
                              className="btn-ghost"
                              style={{ padding: "5px 8px", fontSize: 12 }}
                              onClick={() => onStartMessage?.(m.user_id)}
                            >
                              💬
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                    {m.bio && <p className="page-sub" style={{ fontSize: 12, margin: "6px 0" }}>{m.bio}</p>}
                    <div className="tag-row" style={{ marginBottom: 0 }}>
                      {(m.interests || []).slice(0, 4).map((t, i) => (
                        <span key={i} className="tag-pill" style={{ fontSize: 11 }}>{t}</span>
                      ))}
                    </div>
                  </article>
                ))
              )}
            </section>

            {/* PANEL 4: University Posts & Discussions */}
            <section className="card" aria-label="Posts and Discussions" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border)", paddingBottom: 8 }}>
                <div>
                  <h3 style={{ margin: 0 }}>4. Posts &amp; Discussions</h3>
                  <div className="page-sub" style={{ fontSize: 12 }}>Campus threads, notes, replication logs &amp; comments</div>
                </div>
                <span className="tag-pill">{posts.total} results</span>
              </div>

              {loading ? (
                <p className="page-sub">Searching campus discussions...</p>
              ) : posts.items.length === 0 ? (
                <p className="page-sub">No matching posts or discussions found.</p>
              ) : (
                posts.items.map((p) => (
                  <article key={p.id} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 4 }}>
                      <span className="page-sub" style={{ fontSize: 12 }}>
                        {p.author_name} · {p.department} · {formatRelativeDate(p.created_at)}
                      </span>
                      <span className="page-sub" style={{ fontSize: 11.5 }}>▲ {p.upvotes} · 💬 {p.comment_count || 0}</span>
                    </div>
                    <button type="button" className="post-title" style={{ fontSize: 14.5, margin: "0 0 4px" }} onClick={() => onOpenPost?.(p.id)}>
                      {p.title}
                    </button>
                    <p className="page-sub" style={{ fontSize: 12.2, margin: "0 0 6px" }}>
                      {p.body?.slice(0, 160)}{p.body?.length > 160 ? "..." : ""}
                    </p>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      {p.paper_id && (
                        <button type="button" className="btn-ghost" style={{ fontSize: 12 }} onClick={() => onOpenPaper?.(p.paper_id)}>
                          📄 Attached: {p.paper_title} ↗
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn-ghost"
                        style={{ fontSize: 12 }}
                        onClick={() =>
                          onShareItem?.({
                            content_type: "post",
                            content_id: String(p.id),
                            post_id: p.id,
                            title: p.title,
                            subtitle: `${p.author_name} · ${p.department}`,
                          })
                        }
                      >
                        ↗ Share
                      </button>
                    </div>
                  </article>
                ))
              )}
            </section>
          </div>

          {results && (
            <div style={{ display: "flex", justifyContent: "center", gap: 12, marginTop: 18 }}>
              <button
                type="button"
                className="btn-secondary"
                disabled={loading || offset === 0}
                onClick={() => runSearch({ off: Math.max(0, offset - limit), recordHistory: false })}
              >
                ‹ Previous Page
              </button>
              <span className="tag-pill" style={{ alignSelf: "center" }}>
                Page {Math.floor(offset / limit) + 1}
              </span>
              <button
                type="button"
                className="btn-secondary"
                disabled={
                  loading ||
                  Math.max(external.total, library.total, researchers.total, posts.total) <= offset + limit
                }
                onClick={() => runSearch({ off: offset + limit, recordHistory: false })}
              >
                Next Page ›
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
