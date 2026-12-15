import React, { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut, formatRelativeDate, getAuthToken } from "../api";

const PAGE_SIZE = 120;

export function LibraryView({ initialDocId, onClearInitialDoc, onAskDocument, onShareItem, commonsStats, notify }) {
  const [viewMode, setViewMode] = useState("browse"); // browse | saved | shared_catalog | recommended | rss
  const [scope, setScope] = useState("all");
  const [query, setQuery] = useState("");
  const [docs, setDocs] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");

  // F3: Collections, Personal Saved Items, Private Notes & Shared Catalog
  const [collections, setCollections] = useState([]);
  const [activeCollectionId, setActiveCollectionId] = useState(null);
  const [savedItems, setSavedItems] = useState([]);
  const [savedLoading, setSavedLoading] = useState(false);
  const [newColName, setNewColName] = useState("");
  const [newColDesc, setNewColDesc] = useState("");
  const [creatingCol, setCreatingCol] = useState(false);
  const [editingCol, setEditingCol] = useState(null); // {id, name, description}

  const [saveModalOpen, setSaveModalOpen] = useState(false);
  const [saveType, setSaveType] = useState("url"); // url | doi | arxiv | article | paper
  const [saveTitle, setSaveTitle] = useState("");
  const [saveUrl, setSaveUrl] = useState("");
  const [saveDoi, setSaveDoi] = useState("");
  const [saveArxiv, setSaveArxiv] = useState("");
  const [saveAuthors, setSaveAuthors] = useState("");
  const [saveDept, setSaveDept] = useState("CSE");
  const [saveNotes, setSaveNotes] = useState("");
  const [saveColIds, setSaveColIds] = useState(new Set());
  const [savingItem, setSavingItem] = useState(false);

  const [editingNoteId, setEditingNoteId] = useState(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [noteColDraft, setNoteColDraft] = useState(new Set());
  const [savingNote, setSavingNote] = useState(false);

  const [sharedCatalog, setSharedCatalog] = useState([]);
  const [sharedLoading, setSharedLoading] = useState(false);
  const [recommendedPapers, setRecommendedPapers] = useState([]);
  const [recommendedMeta, setRecommendedMeta] = useState(null);
  const [recLoading, setRecLoading] = useState(false);
  const [rssArticles, setRssArticles] = useState([]);
  const [rssLoading, setRssLoading] = useState(false);

  // Upload PDF & External Import
  const [uploadOpen, setUploadOpen] = useState(false);
  const [pdfFile, setPdfFile] = useState(null);
  const [upTitle, setUpTitle] = useState("");
  const [upAuthors, setUpAuthors] = useState("");
  const [upYear, setUpYear] = useState("");
  const [upVisibility, setUpVisibility] = useState("private");
  const [uploading, setUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState(null);
  const [uploadFileKey, setUploadFileKey] = useState(0);

  const [importTab, setImportTab] = useState("arxiv");
  const [importOpen, setImportOpen] = useState(false);
  const [importQuery, setImportQuery] = useState("");
  const [importCount, setImportCount] = useState(2);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState("");
  const [deletingId, setDeletingId] = useState(null);

  // PDF Viewer + Co-save Recommendations
  const [viewerDoc, setViewerDoc] = useState(null);
  const [viewerPageNum, setViewerPageNum] = useState(1);
  const [viewerPageData, setViewerPageData] = useState(null);
  const [loadingPage, setLoadingPage] = useState(false);
  const [shareEmail, setShareEmail] = useState("");
  const [shareMsg, setShareMsg] = useState("");
  const [sharingDoc, setSharingDoc] = useState(false);
  const [cosaves, setCosaves] = useState([]);
  const [cosavesLoading, setCosavesLoading] = useState(false);
  const [viewerNoteDraft, setViewerNoteDraft] = useState("");
  const [viewerSavingLibrary, setViewerSavingLibrary] = useState(false);

  const loadCollections = async () => {
    try {
      const cols = await apiGet("/library/collections");
      setCollections(Array.isArray(cols) ? cols : []);
    } catch {
      setCollections([]);
    }
  };

  const loadDocs = async (sc = scope, q = query, appendOffset = 0) => {
    if (appendOffset === 0) setLoading(true);
    else setLoadingMore(true);
    setError("");
    try {
      const qs = new URLSearchParams({
        scope: sc,
        limit: String(PAGE_SIZE),
        offset: String(appendOffset),
      });
      if (q.trim()) qs.set("q", q.trim());
      const rows = await apiGet(`/documents?${qs.toString()}`);
      const list = Array.isArray(rows) ? rows : [];
      setHasMore(list.length === PAGE_SIZE);
      setDocs((prev) => (appendOffset === 0 ? list : [...prev, ...list]));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  };

  const loadSaved = async (colId = activeCollectionId, q = query) => {
    setSavedLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "150" });
      if (colId) qs.set("collection_id", String(colId));
      if (q.trim()) qs.set("q", q.trim());
      const rows = await apiGet(`/library/saved?${qs.toString()}`);
      setSavedItems(Array.isArray(rows) ? rows : []);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSavedLoading(false);
    }
  };

  const loadSharedCatalog = async (q = query) => {
    setSharedLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "100" });
      if (q.trim()) qs.set("q", q.trim());
      const rows = await apiGet(`/library/shared?${qs.toString()}`);
      setSharedCatalog(Array.isArray(rows) ? rows : []);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSharedLoading(false);
    }
  };

  const loadRecommended = async () => {
    setRecLoading(true);
    try {
      const res = await apiGet("/recommendations/papers?limit=16");
      setRecommendedPapers(Array.isArray(res?.items) ? res.items : []);
      setRecommendedMeta(res);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setRecLoading(false);
    }
  };

  const loadRss = async (q = query) => {
    setRssLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "60" });
      if (q.trim()) qs.set("q", q.trim());
      const rows = await apiGet(`/library/rss?${qs.toString()}`);
      setRssArticles(Array.isArray(rows) ? rows : []);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setRssLoading(false);
    }
  };

  useEffect(() => {
    loadCollections();
  }, []);

  useEffect(() => {
    if (viewMode === "browse") loadDocs(scope, query, 0);
    if (viewMode === "saved") loadSaved(activeCollectionId, query);
    if (viewMode === "shared_catalog") loadSharedCatalog(query);
    if (viewMode === "recommended") loadRecommended();
    if (viewMode === "rss") loadRss(query);
  }, [viewMode, scope, activeCollectionId]);

  const loadPageText = async (docId, pageNum) => {
    setLoadingPage(true);
    try {
      const p = await apiGet(`/documents/${docId}/pages/${pageNum}`);
      setViewerPageData(p);
    } catch {
      setViewerPageData(null);
    } finally {
      setLoadingPage(false);
    }
  };

  const openViewer = async (docId) => {
    try {
      const detail = await apiGet(`/documents/${docId}`);
      setViewerDoc(detail);
      setViewerPageNum(1);
      setViewerPageData(null);
      setShareMsg("");
      setViewerNoteDraft("");
      loadPageText(docId, 1);

      setCosavesLoading(true);
      apiGet(`/recommendations/cosaves/${docId}?limit=6`)
        .then((res) => setCosaves(Array.isArray(res?.items) ? res.items : []))
        .catch(() => setCosaves([]))
        .finally(() => setCosavesLoading(false));
    } catch (err) {
      notify?.(err.message);
    }
  };

  const refreshViewerDoc = async (docId) => {
    try {
      const detail = await apiGet(`/documents/${docId}`);
      setViewerDoc(detail);
    } catch {
      // Ignore silent refresh failure
    }
  };

  useEffect(() => {
    if (initialDocId) {
      openViewer(initialDocId);
      onClearInitialDoc?.();
    }
  }, [initialDocId]);

  const handleSavePaperQuick = async (doc, notes = "", colIds = []) => {
    try {
      await apiPost("/library/saved", {
        item_type: "paper",
        paper_id: doc.id,
        private_notes: notes,
        collection_ids: colIds,
      });
      setDocs((prev) =>
        prev.map((d) =>
          d.id === doc.id
            ? { ...d, user_saved: true, save_count: Number(d.save_count || 0) + (d.user_saved ? 0 : 1) }
            : d
        )
      );
      if (viewerDoc?.id === doc.id) {
        setViewerDoc((prev) => ({
          ...prev,
          user_saved: true,
          save_count: Number(prev?.save_count || 0) + (prev?.user_saved ? 0 : 1),
        }));
      }
      loadCollections();
      notify?.(`Saved "${doc.title}" to your Research Library & Campus Catalog.`);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleSaveExternalItem = async (e) => {
    e.preventDefault();
    if (savingItem) return;
    setSavingItem(true);
    try {
      await apiPost("/library/saved", {
        item_type: saveType,
        title: saveTitle.trim() || null,
        source_url: saveUrl.trim() || null,
        doi: saveDoi.trim() || null,
        arxiv_id: saveArxiv.trim() || null,
        authors: saveAuthors.split(",").map((x) => x.trim()).filter(Boolean),
        department: saveDept,
        private_notes: saveNotes.trim(),
        collection_ids: Array.from(saveColIds),
      });
      setSaveModalOpen(false);
      setSaveTitle("");
      setSaveUrl("");
      setSaveDoi("");
      setSaveArxiv("");
      setSaveAuthors("");
      setSaveNotes("");
      setSaveColIds(new Set());
      loadCollections();
      if (viewMode === "saved") loadSaved(activeCollectionId, query);
      if (viewMode === "shared_catalog") loadSharedCatalog(query);
      notify?.("Research item saved to your personal library & university catalog!");
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSavingItem(false);
    }
  };

  const handleCreateCollection = async (e) => {
    e.preventDefault();
    if (!newColName.trim() || creatingCol) return;
    setCreatingCol(true);
    try {
      const col = await apiPost("/library/collections", {
        name: newColName.trim(),
        description: newColDesc.trim() || null,
      });
      setCollections((prev) => [col, ...prev.filter((c) => c.id !== col.id)]);
      setNewColName("");
      setNewColDesc("");
      notify?.(`Created collection "${col.name}"`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setCreatingCol(false);
    }
  };

  const handleRenameCollection = async (e) => {
    e.preventDefault();
    if (!editingCol || !editingCol.name.trim()) return;
    try {
      const upd = await apiPut(`/library/collections/${editingCol.id}`, {
        name: editingCol.name.trim(),
        description: editingCol.description || null,
      });
      setCollections((prev) => prev.map((c) => (c.id === upd.id ? upd : c)));
      setEditingCol(null);
      notify?.(`Renamed collection to "${upd.name}"`);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleDeleteCollection = async (col) => {
    try {
      await apiDelete(`/library/collections/${col.id}`);
      setCollections((prev) => prev.filter((c) => c.id !== col.id));
      if (activeCollectionId === col.id) setActiveCollectionId(null);
      notify?.(`Deleted collection "${col.name}"`);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleSaveNotesAndCollections = async (savedItemId) => {
    if (savingNote) return;
    setSavingNote(true);
    try {
      const upd = await apiPut(`/library/saved/${savedItemId}`, {
        private_notes: noteDraft,
        collection_ids: Array.from(noteColDraft),
      });
      setSavedItems((prev) => prev.map((it) => (it.saved_item_id === savedItemId ? upd : it)));
      setEditingNoteId(null);
      loadCollections();
      notify?.("Saved private notes & collections.");
    } catch (err) {
      notify?.(err.message);
    } finally {
      setSavingNote(false);
    }
  };

  const handleRemoveSaved = async (savedItemId) => {
    try {
      await apiDelete(`/library/saved/${savedItemId}`);
      setSavedItems((prev) => prev.filter((it) => it.saved_item_id !== savedItemId));
      loadCollections();
      notify?.("Removed from your saved items.");
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleUpload = async (e) => {
    e.preventDefault();
    if (!pdfFile) {
      setUploadStatus({ type: "error", msg: "Choose a PDF file first." });
      return;
    }
    setUploading(true);
    setUploadStatus({ type: "ok", msg: `Extracting pages, OCR (if scanned), chunking & embedding ${pdfFile.name}...` });
    try {
      const form = new FormData();
      form.append("file", pdfFile);
      form.append("visibility", upVisibility);
      if (upTitle.trim()) form.append("title", upTitle.trim());
      if (upAuthors.trim()) form.append("authors", upAuthors.trim());
      if (upYear.trim()) form.append("year", upYear.trim());
      const res = await apiPost("/documents/upload", form);
      setUploadStatus({
        type: "ok",
        msg: res.skipped
          ? `Already indexed as #${res.paper_id}: ${res.title} (${res.page_count} pages, ${res.passage_count} passages)`
          : `Processed #${res.paper_id}: ${res.title} (${res.page_count} pages, ${res.passage_count} passages)`,
      });
      setPdfFile(null);
      setUploadFileKey((k) => k + 1);
      setUpTitle("");
      setUpAuthors("");
      setUpYear("");
      await loadDocs(scope, query);
    } catch (err) {
      setUploadStatus({ type: "error", msg: err.message });
    } finally {
      setUploading(false);
    }
  };

  const handleImportExternal = async (e) => {
    e.preventDefault();
    if (!importQuery.trim()) return;
    setImporting(true);
    setImportError("");
    try {
      const val = importQuery.trim();
      const endpoint = importTab === "arxiv" ? "/ingest/arxiv" : "/ingest/openalex";
      const payload =
        importTab === "arxiv"
          ? /\d/.test(val) && (val.includes(".") || val.toLowerCase().includes("arxiv.org"))
            ? { arxiv_ids: [val] }
            : { query: val, max_results: Number(importCount) || 2 }
          : /^W\d+$/i.test(val)
          ? { work_ids: [val] }
          : { query: val, max_results: Number(importCount) || 2 };
      const items = await apiPost(endpoint, payload);
      notify?.(`Indexed ${items.length} paper(s) from ${importTab}.`);
      setImportOpen(false);
      setImportQuery("");
      loadDocs(scope, query);
    } catch (err) {
      setImportError(err.message);
      notify?.(err.message);
    } finally {
      setImporting(false);
    }
  };

  const handleDelete = async (doc) => {
    if (deletingId === doc.id) return;
    setDeletingId(doc.id);
    try {
      await apiDelete(`/documents/${doc.id}`);
      setDocs((prev) => prev.filter((d) => d.id !== doc.id));
      if (viewerDoc?.id === doc.id) setViewerDoc(null);
      notify?.(`Deleted "${doc.title}"`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setDeletingId(null);
    }
  };

  const handleShareDoc = async (e) => {
    e.preventDefault();
    if (!viewerDoc || !shareEmail.trim() || sharingDoc) return;
    setShareMsg("");
    setSharingDoc(true);
    try {
      const res = await apiPost(`/documents/${viewerDoc.id}/share`, {
        email: shareEmail.trim(),
        access_level: "read",
      });
      setShareMsg(`Shared with ${res.shared_with_name} (${res.shared_with_email}).`);
      setShareEmail("");
      refreshViewerDoc(viewerDoc.id);
    } catch (err) {
      setShareMsg(`Error: ${err.message}`);
    } finally {
      setSharingDoc(false);
    }
  };

  const token = getAuthToken();

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Research Library &amp; Collections</h1>
          <p className="page-sub">
            Manage personal collections &amp; private notes, browse university-wide shared literature, inspect PDFs, and view co-save recommendations.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => setSaveModalOpen(true)}
          >
            🔖 Save DOI / arXiv / URL
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              setImportError("");
              setImportOpen(true);
            }}
          >
            Import arXiv / OpenAlex
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={() => {
              setUploadStatus(null);
              setUploadOpen(true);
            }}
          >
            ＋ Upload PDF
          </button>
        </div>
      </div>

      {/* Primary Library Mode Tabs */}
      <div className="tabs-row" style={{ marginBottom: 10 }}>
        {[
          { id: "browse", label: "📚 PDF Corpus & Uploads" },
          { id: "saved", label: `🔖 My Saved & Collections (${collections.length})` },
          { id: "shared_catalog", label: "🏛️ University Shared Library" },
          { id: "recommended", label: "✨ Recommended Papers" },
          { id: "rss", label: "📰 Curated Research RSS" },
        ].map((m) => (
          <button
            key={m.id}
            type="button"
            className={`tab-chip ${viewMode === m.id ? "active" : ""}`}
            onClick={() => setViewMode(m.id)}
          >
            {m.label}
          </button>
        ))}
      </div>

      {/* Search bar across active mode */}
      {viewMode !== "recommended" && (
        <form
          style={{ display: "flex", gap: 10, marginBottom: 16, alignItems: "center" }}
          onSubmit={(e) => {
            e.preventDefault();
            if (viewMode === "browse") loadDocs(scope, query, 0);
            if (viewMode === "saved") loadSaved(activeCollectionId, query);
            if (viewMode === "shared_catalog") loadSharedCatalog(query);
            if (viewMode === "rss") loadRss(query);
          }}
        >
          <input
            className="input"
            placeholder={
              viewMode === "saved"
                ? "Filter your saved items and private notes..."
                : "Search titles, abstracts, or authors..."
            }
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="submit" className="btn-secondary">
            Filter
          </button>
          {query && (
            <button
              type="button"
              className="btn-ghost"
              onClick={() => {
                setQuery("");
                if (viewMode === "browse") loadDocs(scope, "", 0);
                if (viewMode === "saved") loadSaved(activeCollectionId, "");
                if (viewMode === "shared_catalog") loadSharedCatalog("");
                if (viewMode === "rss") loadRss("");
              }}
            >
              Clear
            </button>
          )}
        </form>
      )}

      {/* VIEW 1: BROWSE PDF CORPUS */}
      {viewMode === "browse" && (
        <>
          <div className="tabs-row">
            {[
              { id: "all", label: "All Accessible" },
              { id: "mine", label: "My Uploads" },
              { id: "shared", label: "Shared With Me" },
              { id: "library", label: "University Library" },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                className={`tab-chip ${scope === t.id ? "active" : ""}`}
                onClick={() => setScope(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>

          {!loading && docs.length > 0 && (
            <div className="page-sub" style={{ marginBottom: 12, fontSize: 12.5 }}>
              Showing {docs.length} paper{docs.length === 1 ? "" : "s"}
              {scope === "all" && commonsStats?.papers ? ` (out of ${commonsStats.papers}+ indexed in campus library)` : ""}
            </div>
          )}

          {error && <div className="alert alert-error">{error}</div>}
          {loading ? (
            <div className="card">Loading documents...</div>
          ) : docs.length === 0 ? (
            <div className="card">
              <h4 style={{ margin: "0 0 6px" }}>No documents in this view</h4>
              <p className="page-sub">Upload a PDF to get started with private or shared document Q&amp;A.</p>
            </div>
          ) : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(320px, 1fr))", gap: 14 }}>
              {docs.map((doc) => (
                <div key={doc.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                    <span className="tag-pill">
                      {doc.visibility === "private"
                        ? "🔒 Private"
                        : doc.visibility === "shared"
                        ? "👥 Shared"
                        : `📚 ${doc.source}`}
                    </span>
                    <span className="tag-pill">
                      {doc.processing_status === "failed"
                        ? "⚠ Failed"
                        : `${doc.page_count || 0}p · 🔖 ${doc.save_count || 0} saves`}
                    </span>
                  </div>

                  <button
                    type="button"
                    className="post-title"
                    style={{ fontSize: 15.5, margin: 0 }}
                    onClick={() => openViewer(doc.id)}
                  >
                    {doc.title}
                  </button>

                  <div className="page-sub" style={{ fontSize: 12 }}>
                    {(doc.authors || []).slice(0, 3).join(", ") || "Authors n/a"}
                    {doc.published_year ? ` · ${doc.published_year}` : ""} · Uploaded {formatRelativeDate(doc.created_at)}
                  </div>

                  {doc.processing_status === "failed" && doc.processing_error && (
                    <div className="alert alert-error" style={{ fontSize: 12 }}>
                      {doc.processing_error}
                    </div>
                  )}

                  <div style={{ display: "flex", gap: 6, marginTop: "auto", paddingTop: 6, flexWrap: "wrap" }}>
                    <button type="button" className="btn-secondary" style={{ flex: 1 }} onClick={() => openViewer(doc.id)}>
                      Open PDF
                    </button>
                    <button
                      type="button"
                      className={doc.user_saved ? "btn-secondary" : "btn-ghost"}
                      onClick={() => handleSavePaperQuick(doc)}
                      title="Save to personal collections & campus library"
                    >
                      {doc.user_saved ? "✓ Saved" : "🔖 Save"}
                    </button>
                    <button
                      type="button"
                      className="btn-primary"
                      onClick={() => onAskDocument?.(doc.id)}
                      disabled={doc.processing_status === "failed"}
                    >
                      Ask AI ✦
                    </button>
                    {onShareItem && (
                      <button
                        type="button"
                        className="btn-ghost"
                        onClick={() =>
                          onShareItem({
                            content_type: "paper",
                            content_id: String(doc.id),
                            paper_id: doc.id,
                            visibility: doc.visibility || "public",
                            title: doc.title,
                            subtitle: (doc.authors || []).slice(0, 3).join(", "),
                            source: doc.source,
                          })
                        }
                        title="Share paper"
                      >
                        ↗ Share
                      </button>
                    )}
                    {doc.can_delete && (
                      <button
                        type="button"
                        className="btn-danger"
                        disabled={deletingId === doc.id}
                        onClick={() => handleDelete(doc)}
                        title="Delete document"
                      >
                        {deletingId === doc.id ? "…" : "🗑"}
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {!loading && hasMore && (
            <div style={{ display: "flex", justifyContent: "center", marginTop: 18 }}>
              <button
                type="button"
                className="btn-secondary"
                disabled={loadingMore}
                onClick={() => loadDocs(scope, query, docs.length)}
              >
                {loadingMore ? "Loading more papers..." : `Load More Papers (loaded ${docs.length})`}
              </button>
            </div>
          )}
        </>
      )}

      {/* VIEW 2: PERSONAL COLLECTIONS & SAVED ITEMS (STRICTLY PRIVATE NOTES) */}
      {viewMode === "saved" && (
        <div className="feed-layout" style={{ gridTemplateColumns: "300px 1fr" }}>
          <aside style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="card">
              <h3 style={{ margin: "0 0 10px" }}>My Personal Collections</h3>
              <p className="page-sub" style={{ fontSize: 12, marginBottom: 10 }}>
                Collections and private notes are visible only to you.
              </p>

              <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 14 }}>
                <button
                  type="button"
                  className={`tab-chip ${activeCollectionId === null ? "active" : ""}`}
                  style={{ justifyContent: "space-between", width: "100%" }}
                  onClick={() => setActiveCollectionId(null)}
                >
                  <span>All Saved Items</span>
                  <span>{savedItems.length}</span>
                </button>
                {collections.map((c) => (
                  <div key={c.id} style={{ display: "flex", gap: 4, alignItems: "center" }}>
                    <button
                      type="button"
                      className={`tab-chip ${activeCollectionId === c.id ? "active" : ""}`}
                      style={{ flex: 1, justifyContent: "space-between" }}
                      onClick={() => setActiveCollectionId(c.id)}
                    >
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{c.name}</span>
                      <span>{c.item_count}</span>
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      style={{ padding: "4px 6px", fontSize: 12 }}
                      title="Rename collection"
                      onClick={() => setEditingCol({ id: c.id, name: c.name, description: c.description || "" })}
                    >
                      ✎
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      style={{ padding: "4px 6px", fontSize: 12 }}
                      title="Delete collection"
                      onClick={() => handleDeleteCollection(c)}
                    >
                      🗑
                    </button>
                  </div>
                ))}
              </div>

              {editingCol ? (
                <form onSubmit={handleRenameCollection} style={{ display: "grid", gap: 8, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
                  <label className="field-label">Rename Collection</label>
                  <input
                    className="input"
                    value={editingCol.name}
                    onChange={(e) => setEditingCol((p) => ({ ...p, name: e.target.value }))}
                    required
                  />
                  <div style={{ display: "flex", gap: 6 }}>
                    <button type="submit" className="btn-primary" style={{ flex: 1 }}>Save</button>
                    <button type="button" className="btn-secondary" onClick={() => setEditingCol(null)}>Cancel</button>
                  </div>
                </form>
              ) : (
                <form onSubmit={handleCreateCollection} style={{ display: "grid", gap: 8, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
                  <label className="field-label">New Collection</label>
                  <input
                    className="input"
                    placeholder="e.g., RAG Reading List"
                    value={newColName}
                    onChange={(e) => setNewColName(e.target.value)}
                    required
                  />
                  <input
                    className="input"
                    placeholder="Optional description"
                    value={newColDesc}
                    onChange={(e) => setNewColDesc(e.target.value)}
                  />
                  <button type="submit" className="btn-primary" disabled={creatingCol}>
                    {creatingCol ? "Creating..." : "＋ Create Collection"}
                  </button>
                </form>
              )}
            </div>
          </aside>

          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {savedLoading ? (
              <div className="card">Loading saved library items...</div>
            ) : savedItems.length === 0 ? (
              <div className="card">
                <h4 style={{ margin: "0 0 6px" }}>No saved items yet</h4>
                <p className="page-sub">
                  Save any paper from the PDF Corpus, Unified Search, Shared Catalog, or add an external DOI/arXiv/URL above.
                </p>
              </div>
            ) : (
              savedItems.map((it) => {
                const isEditingNote = editingNoteId === it.saved_item_id;
                return (
                  <div key={it.saved_item_id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        <span className="tag-pill">{it.item_type?.toUpperCase()}</span>
                        <span className="tag-pill">🏛 Saved by {it.shared_save_count || 1} member(s)</span>
                        {(it.collections || []).map((c) => (
                          <span key={c.id} className="tag-pill" style={{ color: "#f6d57a" }}>
                            📁 {c.name}
                          </span>
                        ))}
                      </div>
                      <span className="page-sub" style={{ fontSize: 12 }}>Saved {formatRelativeDate(it.saved_at)}</span>
                    </div>

                    <div style={{ fontWeight: 700, fontSize: 16 }}>{it.title}</div>
                    <div className="page-sub" style={{ fontSize: 12 }}>
                      {(it.authors || []).slice(0, 4).join(", ") || it.source}
                      {it.doi ? ` · DOI: ${it.doi}` : ""}
                      {it.arxiv_id ? ` · arXiv: ${it.arxiv_id}` : ""}
                    </div>

                    {isEditingNote ? (
                      <div className="card" style={{ background: "var(--bg)", padding: 12 }}>
                        <label className="field-label">Private Notes (never visible to other members)</label>
                        <textarea
                          rows={3}
                          className="textarea"
                          value={noteDraft}
                          onChange={(e) => setNoteDraft(e.target.value)}
                          placeholder="Write your private reading notes, hyperparameters, or critiques..."
                        />
                        <label className="field-label" style={{ marginTop: 8 }}>Assign to Collections</label>
                        <div className="tabs-row" style={{ marginBottom: 8 }}>
                          {collections.map((c) => {
                            const checked = noteColDraft.has(c.id);
                            return (
                              <button
                                key={c.id}
                                type="button"
                                className={`tab-chip ${checked ? "active" : ""}`}
                                onClick={() =>
                                  setNoteColDraft((prev) => {
                                    const next = new Set(prev);
                                    if (next.has(c.id)) next.delete(c.id);
                                    else next.add(c.id);
                                    return next;
                                  })
                                }
                              >
                                {checked ? "✓ " : ""}{c.name}
                              </button>
                            );
                          })}
                        </div>
                        <div style={{ display: "flex", gap: 8 }}>
                          <button type="button" className="btn-primary" disabled={savingNote} onClick={() => handleSaveNotesAndCollections(it.saved_item_id)}>
                            {savingNote ? "Saving..." : "Save Notes & Collections"}
                          </button>
                          <button type="button" className="btn-secondary" onClick={() => setEditingNoteId(null)}>Cancel</button>
                        </div>
                      </div>
                    ) : (
                      <div style={{ background: "var(--surface-2)", padding: "8px 12px", borderRadius: 8, fontSize: 13 }}>
                        <strong>Private Note:</strong>{" "}
                        <span style={{ color: it.private_notes ? "#dce2f0" : "var(--muted)" }}>
                          {it.private_notes || "No private note added yet."}
                        </span>
                      </div>
                    )}

                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", paddingTop: 4 }}>
                      {it.paper_id && (
                        <button type="button" className="btn-secondary" onClick={() => openViewer(it.paper_id)}>
                          Open Indexed PDF
                        </button>
                      )}
                      {it.source_url && (
                        <a href={it.source_url} target="_blank" rel="noopener noreferrer" className="btn-secondary">
                          Open External Link ↗
                        </a>
                      )}
                      <button
                        type="button"
                        className="btn-primary"
                        onClick={() => {
                          setEditingNoteId(it.saved_item_id);
                          setNoteDraft(it.private_notes || "");
                          setNoteColDraft(new Set((it.collections || []).map((c) => c.id)));
                        }}
                      >
                        Edit Private Notes / Collections
                      </button>
                      <button type="button" className="btn-ghost" onClick={() => handleRemoveSaved(it.saved_item_id)}>
                        Remove Saved Item
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* VIEW 3: UNIVERSITY-WIDE SHARED LIBRARY */}
      {viewMode === "shared_catalog" && (
        sharedLoading ? (
          <div className="card">Loading XYZ University shared catalog...</div>
        ) : sharedCatalog.length === 0 ? (
          <div className="card">
            <h4>No shared library records matched your filter</h4>
            <p className="page-sub">Any research paper, DOI, arXiv record, or external URL saved by members contributes here.</p>
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(330px, 1fr))", gap: 14 }}>
            {sharedCatalog.map((item) => (
              <div key={item.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <span className="tag-pill">{item.source} · {item.item_type}</span>
                  <span className="tag-pill">🏛 Saved by {item.save_count || 0} member(s)</span>
                </div>
                <div style={{ fontWeight: 700, fontSize: 15.5 }}>{item.title}</div>
                <div className="page-sub" style={{ fontSize: 12 }}>
                  {(item.authors || []).slice(0, 3).join(", ") || "XYZ University Library"}
                  {item.published_year ? ` · ${item.published_year}` : ""}
                  {item.doi ? ` · DOI: ${item.doi}` : ""}
                  {item.arxiv_id ? ` · arXiv: ${item.arxiv_id}` : ""}
                </div>
                {item.abstract && (
                  <p className="page-sub" style={{ fontSize: 12.5, margin: 0 }}>
                    {item.abstract.slice(0, 170)}{item.abstract.length > 170 ? "..." : ""}
                  </p>
                )}
                {(item.related_collections || []).length > 0 && (
                  <div className="tag-row" style={{ marginBottom: 0 }}>
                    {item.related_collections.map((c) => (
                      <span key={c.id} className="tag-pill" style={{ color: "#f6d57a" }}>Your Collection: {c.name}</span>
                    ))}
                  </div>
                )}
                <div style={{ display: "flex", gap: 8, marginTop: "auto", paddingTop: 6, flexWrap: "wrap" }}>
                  {item.paper_id && (
                    <button type="button" className="btn-secondary" onClick={() => openViewer(item.paper_id)}>
                      Open PDF
                    </button>
                  )}
                  {item.source_url && (
                    <a href={item.source_url} target="_blank" rel="noopener noreferrer" className="btn-ghost">
                      Source ↗
                    </a>
                  )}
                  <button
                    type="button"
                    className={item.user_saved ? "btn-secondary" : "btn-primary"}
                    onClick={async () => {
                      await apiPost("/library/saved", {
                        item_type: item.item_type || "paper",
                        paper_id: item.paper_id,
                        title: item.title,
                        source_url: item.source_url,
                        doi: item.doi,
                        arxiv_id: item.arxiv_id,
                      });
                      notify?.("Saved to your personal library!");
                      loadSharedCatalog(query);
                      loadCollections();
                    }}
                  >
                    {item.user_saved ? "✓ In My Library" : "🔖 Save"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )
      )}

      {/* VIEW 4: F6 RECOMMENDED PAPERS */}
      {viewMode === "recommended" && (
        recLoading ? (
          <div className="card">Computing personalized &amp; collaborative paper recommendations...</div>
        ) : (
          <div>
            {recommendedMeta && (
              <div className="why-pill" style={{ marginBottom: 14 }}>
                Strategy: {recommendedMeta.cold_start ? "Cold-Start Interests + Citation PageRank" : "Hybrid Explicit Interests + Behavioral History + FP-Growth Co-Save Collaborative Filtering"}
              </div>
            )}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(330px, 1fr))", gap: 14 }}>
              {recommendedPapers.map((p) => (
                <div key={p.paper_id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                    <span className="why-pill">{p.why_recommended}</span>
                    <span className="tag-pill">🔖 {p.save_count || 0} saves</span>
                  </div>
                  <button type="button" className="post-title" style={{ fontSize: 15.5, margin: 0 }} onClick={() => openViewer(p.paper_id)}>
                    {p.title}
                  </button>
                  <div className="page-sub" style={{ fontSize: 12 }}>
                    {(p.authors || []).slice(0, 3).join(", ")} · {p.published_year || "n/a"} · PageRank {Number(p.pagerank || 0).toFixed(4)}
                  </div>
                  <div style={{ display: "flex", gap: 8, marginTop: "auto", paddingTop: 6 }}>
                    <button type="button" className="btn-secondary" style={{ flex: 1 }} onClick={() => openViewer(p.paper_id)}>
                      Inspect &amp; Co-saves
                    </button>
                    <button type="button" className="btn-primary" onClick={() => handleSavePaperQuick({ id: p.paper_id, title: p.title })}>
                      🔖 Save
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )
      )}

      {/* VIEW 5: CURATED RSS & RESEARCH NEWS */}
      {viewMode === "rss" && (
        rssLoading ? (
          <div className="card">Loading curated RSS &amp; Atom articles...</div>
        ) : rssArticles.length === 0 ? (
          <div className="card"><h4>No RSS articles matched</h4></div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(330px, 1fr))", gap: 14 }}>
            {rssArticles.map((art) => (
              <div key={art.article_id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <span className="tag-pill">{art.feed_name}</span>
                  <span className="tag-pill">{art.department}</span>
                </div>
                <div style={{ fontWeight: 700, fontSize: 15 }}>{art.title}</div>
                <p className="page-sub" style={{ fontSize: 12.5 }}>{art.summary?.slice(0, 180)}</p>
                <div style={{ display: "flex", gap: 8, marginTop: "auto" }}>
                  <a href={art.url} target="_blank" rel="noopener noreferrer" className="btn-secondary" style={{ flex: 1, textAlign: "center" }}>
                    Read Article ↗
                  </a>
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={async () => {
                      await apiPost("/library/saved", {
                        item_type: "article",
                        title: art.title,
                        abstract: art.summary,
                        source: art.feed_name,
                        source_url: art.url,
                        department: art.department,
                      });
                      notify?.(`Saved "${art.title}" to your library!`);
                      loadCollections();
                    }}
                  >
                    🔖 Save Article
                  </button>
                </div>
              </div>
            ))}
          </div>
        )
      )}

      {/* MODAL: SAVE URL / DOI / ARXIV / ARTICLE */}
      {saveModalOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setSaveModalOpen(false)}>
          <div className="modal-panel">
            <div className="modal-head">
              <h2>Save Research Item</h2>
              <button type="button" className="btn-ghost" onClick={() => setSaveModalOpen(false)}>✕</button>
            </div>
            <form onSubmit={handleSaveExternalItem}>
              <label className="field-label">Item Type</label>
              <select className="select" value={saveType} onChange={(e) => setSaveType(e.target.value)}>
                <option value="url">External Academic URL</option>
                <option value="doi">DOI Record</option>
                <option value="arxiv">arXiv Paper</option>
                <option value="article">Academic Article / Blog</option>
                <option value="paper">Research Paper Metadata</option>
              </select>
              <label className="field-label">Title</label>
              <input className="input" value={saveTitle} onChange={(e) => setSaveTitle(e.target.value)} placeholder="Paper or article title" />
              <div className="form-grid-2">
                <div>
                  <label className="field-label">DOI (optional)</label>
                  <input className="input" value={saveDoi} onChange={(e) => setSaveDoi(e.target.value)} placeholder="10.48550/arXiv..." />
                </div>
                <div>
                  <label className="field-label">arXiv ID (optional)</label>
                  <input className="input" value={saveArxiv} onChange={(e) => setSaveArxiv(e.target.value)} placeholder="2005.11401" />
                </div>
              </div>
              <label className="field-label">External URL</label>
              <input className="input" type="url" value={saveUrl} onChange={(e) => setSaveUrl(e.target.value)} placeholder="https://..." />
              <div className="form-grid-2">
                <div>
                  <label className="field-label">Authors (comma-separated)</label>
                  <input className="input" value={saveAuthors} onChange={(e) => setSaveAuthors(e.target.value)} />
                </div>
                <div>
                  <label className="field-label">Department</label>
                  <select className="select" value={saveDept} onChange={(e) => setSaveDept(e.target.value)}>
                    {["CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"].map((d) => (
                      <option key={d} value={d}>{d}</option>
                    ))}
                  </select>
                </div>
              </div>
              <label className="field-label">Private Notes</label>
              <textarea rows={2} className="textarea" value={saveNotes} onChange={(e) => setSaveNotes(e.target.value)} placeholder="Personal annotations (never shared)..." />
              {collections.length > 0 && (
                <>
                  <label className="field-label">Add to Collections</label>
                  <div className="tabs-row" style={{ marginBottom: 8 }}>
                    {collections.map((c) => {
                      const active = saveColIds.has(c.id);
                      return (
                        <button
                          key={c.id}
                          type="button"
                          className={`tab-chip ${active ? "active" : ""}`}
                          onClick={() =>
                            setSaveColIds((prev) => {
                              const next = new Set(prev);
                              if (next.has(c.id)) next.delete(c.id);
                              else next.add(c.id);
                              return next;
                            })
                          }
                        >
                          {active ? "✓ " : ""}{c.name}
                        </button>
                      );
                    })}
                  </div>
                </>
              )}
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
                <button type="button" className="btn-secondary" onClick={() => setSaveModalOpen(false)}>Cancel</button>
                <button type="submit" className="btn-primary" disabled={savingItem}>
                  {savingItem ? "Saving..." : "Save to Library"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL: UPLOAD PDF */}
      {uploadOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setUploadOpen(false)}>
          <div className="modal-panel">
            <div className="modal-head">
              <h2>Upload Research PDF</h2>
              <button type="button" className="btn-ghost" onClick={() => setUploadOpen(false)}>✕</button>
            </div>
            <form onSubmit={handleUpload}>
              <label className="field-label">Select PDF File (max 50 MB)</label>
              <input
                key={uploadFileKey}
                type="file"
                accept=".pdf,application/pdf"
                className="input"
                onChange={(e) => {
                  setPdfFile(e.target.files?.[0] || null);
                  setUploadStatus(null);
                }}
                required
              />
              <label className="field-label">Title (optional — auto-extracted from PDF if blank)</label>
              <input className="input" value={upTitle} onChange={(e) => setUpTitle(e.target.value)} />
              <div className="form-grid-2">
                <div>
                  <label className="field-label">Authors (comma-separated)</label>
                  <input className="input" value={upAuthors} onChange={(e) => setUpAuthors(e.target.value)} />
                </div>
                <div>
                  <label className="field-label">Year</label>
                  <input type="number" min="1900" max="2040" className="input" value={upYear} onChange={(e) => setUpYear(e.target.value)} />
                </div>
              </div>
              <label className="field-label">Access &amp; Privacy</label>
              <select className="select" value={upVisibility} onChange={(e) => setUpVisibility(e.target.value)}>
                <option value="private">Private (only you can read, search, or ask AI)</option>
                <option value="shared">Shared (you + colleagues you grant access)</option>
                <option value="public">Public (visible in Campus Library)</option>
              </select>

              {uploadStatus && (
                <div className={`alert ${uploadStatus.type === "error" ? "alert-error" : "alert-ok"}`}>
                  {uploadStatus.msg}
                </div>
              )}

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
                <button type="button" className="btn-secondary" onClick={() => setUploadOpen(false)}>Close</button>
                <button type="submit" className="btn-primary" disabled={uploading}>
                  {uploading ? "Processing PDF..." : "Upload & Index"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL: IMPORT ARXIV / OPENALEX */}
      {importOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setImportOpen(false)}>
          <div className="modal-panel">
            <div className="modal-head">
              <h2>Import From Academic Sources</h2>
              <button type="button" className="btn-ghost" onClick={() => setImportOpen(false)}>✕</button>
            </div>
            <div className="tabs-row">
              <button
                type="button"
                className={`tab-chip ${importTab === "arxiv" ? "active" : ""}`}
                onClick={() => {
                  setImportTab("arxiv");
                  setImportError("");
                }}
              >
                arXiv
              </button>
              <button
                type="button"
                className={`tab-chip ${importTab === "openalex" ? "active" : ""}`}
                onClick={() => {
                  setImportTab("openalex");
                  setImportError("");
                }}
              >
                OpenAlex
              </button>
            </div>
            <form onSubmit={handleImportExternal}>
              <label className="field-label">{importTab === "arxiv" ? "arXiv ID or Topic" : "OpenAlex Work ID or Topic"}</label>
              <input
                className="input"
                placeholder={importTab === "arxiv" ? "e.g., 1706.03762 or retrieval augmented generation" : "e.g., W2741809807 or HNSW"}
                value={importQuery}
                onChange={(e) => setImportQuery(e.target.value)}
                required
              />
              <label className="field-label">Max Papers</label>
              <input type="number" min="1" max="10" className="input" value={importCount} onChange={(e) => setImportCount(e.target.value)} />
              {importError && <div className="alert alert-error">{importError}</div>}
              <button type="submit" className="btn-primary" style={{ marginTop: 14, width: "100%" }} disabled={importing}>
                {importing ? "Downloading & Indexing..." : "Download & Index"}
              </button>
            </form>
          </div>
        </div>
      )}

      {/* MODAL: PDF VIEWER + SAVE + CO-SAVE RECOMMENDATIONS */}
      {viewerDoc && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setViewerDoc(null)}>
          <div className="modal-panel modal-panel-wide" style={{ width: "min(1220px, 100%)" }}>
            <div className="modal-head">
              <div>
                <h2>{viewerDoc.title}</h2>
                <p className="page-sub">
                  {viewerDoc.page_count} pages · {viewerDoc.passage_count} indexed chunks · Visibility:{" "}
                  <strong>{viewerDoc.visibility}</strong> · 🔖 Saved by <strong>{viewerDoc.save_count || 0}</strong> member(s)
                </p>
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => {
                    const id = viewerDoc.id;
                    setViewerDoc(null);
                    onAskDocument?.(id);
                  }}
                >
                  Ask AI About This PDF ✦
                </button>
                <button type="button" className="btn-ghost" onClick={() => setViewerDoc(null)}>✕</button>
              </div>
            </div>

            <div className="pdf-viewer-grid">
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8 }}>
                  <span className="page-sub" style={{ fontSize: 12 }}>Embedded PDF Preview (Page {viewerPageNum})</span>
                  <div style={{ display: "flex", gap: 8 }}>
                    <a
                      href={`/api/documents/${viewerDoc.id}/file${token ? `?token=${encodeURIComponent(token)}` : ""}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn-secondary"
                      style={{ padding: "5px 10px", fontSize: 12 }}
                    >
                      Open PDF ↗
                    </a>
                    <a
                      href={`/api/documents/${viewerDoc.id}/file${token ? `?token=${encodeURIComponent(token)}` : ""}`}
                      download={`${(viewerDoc.title || `paper_${viewerDoc.id}`).slice(0, 60)}.pdf`}
                      className="btn-ghost"
                      style={{ padding: "5px 10px", fontSize: 12 }}
                    >
                      Download
                    </a>
                  </div>
                </div>
                <iframe
                  title={viewerDoc.title}
                  className="pdf-frame"
                  src={`/api/documents/${viewerDoc.id}/file${token ? `?token=${encodeURIComponent(token)}` : ""}#page=${viewerPageNum}`}
                />
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className="card" style={{ padding: 12 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <strong>Page-by-Page Text Inspector</strong>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={viewerPageNum <= 1}
                        onClick={() => {
                          const p = viewerPageNum - 1;
                          setViewerPageNum(p);
                          loadPageText(viewerDoc.id, p);
                        }}
                      >
                        ‹ Prev
                      </button>
                      <span className="tag-pill">Page {viewerPageNum} / {Math.max(1, viewerDoc.page_count || 1)}</span>
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={viewerPageNum >= (viewerDoc.page_count || 1)}
                        onClick={() => {
                          const p = viewerPageNum + 1;
                          setViewerPageNum(p);
                          loadPageText(viewerDoc.id, p);
                        }}
                      >
                        Next ›
                      </button>
                    </div>
                  </div>
                  {viewerPageData?.ocr_applied && (
                    <div className="why-pill" style={{ marginTop: 8 }}>OCR fallback applied to scanned page {viewerPageData.page_number}</div>
                  )}
                  <div
                    style={{
                      marginTop: 10,
                      maxHeight: 240,
                      overflowY: "auto",
                      fontSize: 12.8,
                      lineHeight: 1.6,
                      color: "#d4dced",
                      whiteSpace: "pre-wrap",
                      background: "var(--bg)",
                      padding: 10,
                      borderRadius: 8,
                    }}
                  >
                    {loadingPage ? "Loading page text..." : viewerPageData?.text || "No extractable text on this page."}
                  </div>
                </div>

                {/* Quick Save & Private Note */}
                <div className="card" style={{ padding: 12 }}>
                  <strong style={{ display: "block", marginBottom: 6 }}>Save to Library &amp; Private Note</strong>
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      className="input"
                      placeholder="Optional private note for your library..."
                      value={viewerNoteDraft}
                      onChange={(e) => setViewerNoteDraft(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={viewerSavingLibrary}
                      onClick={async () => {
                        setViewerSavingLibrary(true);
                        await handleSavePaperQuick(viewerDoc, viewerNoteDraft);
                        setViewerSavingLibrary(false);
                      }}
                    >
                      {viewerDoc.user_saved ? "Update Save" : "🔖 Save"}
                    </button>
                  </div>
                </div>

                {/* F3 D & F6 C: Members who saved this also saved */}
                <div className="card" style={{ padding: 12 }}>
                  <strong style={{ display: "block", marginBottom: 6 }}>Members who saved this also saved</strong>
                  {cosavesLoading ? (
                    <span className="page-sub" style={{ fontSize: 12 }}>Finding co-save associations...</span>
                  ) : cosaves.length === 0 ? (
                    <span className="page-sub" style={{ fontSize: 12 }}>No co-save associations found for this paper yet.</span>
                  ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 170, overflowY: "auto" }}>
                      {cosaves.map((cs) => (
                        <button
                          key={cs.paper_id}
                          type="button"
                          className="paper-attach-pill"
                          style={{ marginBottom: 0, textAlign: "left" }}
                          onClick={() => openViewer(cs.paper_id)}
                        >
                          <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
                            📄 {cs.title}
                          </span>
                          <span style={{ fontSize: 11.5 }}>
                            {cs.co_count} co-saves · lift {Number(cs.lift || 1).toFixed(2)}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {Array.isArray(viewerDoc.sections) && viewerDoc.sections.length > 0 && (
                  <div className="card" style={{ padding: 12 }}>
                    <strong style={{ display: "block", marginBottom: 6 }}>Document Sections</strong>
                    <div className="tag-row" style={{ marginBottom: 0, maxHeight: 110, overflowY: "auto" }}>
                      {viewerDoc.sections.slice(0, 24).map((sec, idx) => (
                        <button
                          key={idx}
                          type="button"
                          className="tag-pill"
                          style={{ cursor: "pointer" }}
                          onClick={() => {
                            const p = Math.max(1, Number(sec.page_start || 1));
                            setViewerPageNum(p);
                            loadPageText(viewerDoc.id, p);
                          }}
                        >
                          {sec.title} (p. {sec.page_start || 1})
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {viewerDoc.can_edit && (
                  <div className="card" style={{ padding: 12 }}>
                    <strong style={{ display: "block", marginBottom: 6 }}>Share Document Access</strong>
                    <form onSubmit={handleShareDoc} style={{ display: "flex", gap: 8 }}>
                      <input
                        className="input"
                        type="email"
                        placeholder="colleague@xyzuniversity.edu.in"
                        value={shareEmail}
                        onChange={(e) => setShareEmail(e.target.value)}
                        required
                      />
                      <button type="submit" className="btn-primary" disabled={sharingDoc}>
                        {sharingDoc ? "Sharing..." : "Share"}
                      </button>
                    </form>
                    {shareMsg && (
                      <div className={`alert ${shareMsg.startsWith("Error:") ? "alert-error" : "alert-ok"}`}>
                        {shareMsg}
                      </div>
                    )}
                    {(viewerDoc.shared_with || []).length > 0 && (
                      <div className="tag-row" style={{ marginTop: 8, marginBottom: 0 }}>
                        {viewerDoc.shared_with.map((s) => (
                          <span key={s.user_id} className="tag-pill">{s.full_name} ({s.access_level})</span>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
