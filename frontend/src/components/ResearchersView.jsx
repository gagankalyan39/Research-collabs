import React, { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, formatRelativeDate } from "../api";

export function ResearchersView({
  selectedMemberId,
  onSelectMemberId,
  onOpenFullProfile,
  onStartMessage,
  onShareItem,
  onOpenPaper,
  onOpenPost,
  notify,
}) {
  const [researchers, setResearchers] = useState([]);
  const [query, setQuery] = useState("");
  const [dept, setDept] = useState("");
  const [loading, setLoading] = useState(true);
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [followBusyId, setFollowBusyId] = useState(null);

  const loadList = async (q = query, d = dept) => {
    setLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "60" });
      if (q.trim()) qs.set("q", q.trim());
      if (d) qs.set("department", d);
      const rows = await apiGet(`/researchers?${qs.toString()}`);
      setResearchers(Array.isArray(rows) ? rows : []);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadList();
  }, [dept]);

  useEffect(() => {
    if (!selectedMemberId) {
      setDetail(null);
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    apiGet(`/researchers/${selectedMemberId}`)
      .then((d) => setDetail(d))
      .catch((err) => notify?.(err.message))
      .finally(() => setDetailLoading(false));
  }, [selectedMemberId]);

  const toggleFollow = async (member) => {
    if (followBusyId === member.id) return;
    setFollowBusyId(member.id);
    try {
      const res = member.is_following
        ? await apiDelete(`/researchers/${member.id}/follow`)
        : await apiPost(`/researchers/${member.id}/follow`);
      setResearchers((prev) =>
        prev.map((m) =>
          m.id === member.id
            ? { ...m, is_following: res.following, followers_count: res.followers_count }
            : m
        )
      );
      if (detail?.id === member.id) {
        setDetail((prev) => ({
          ...prev,
          is_following: res.following,
          followers_count: res.followers_count,
        }));
      }
      notify?.(res.following ? `Following ${member.name}` : `Unfollowed ${member.name}`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setFollowBusyId(null);
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Researchers Directory</h1>
          <p className="page-sub">
            Discover students, faculty, and researchers matching your interests at XYZ University.
          </p>
        </div>
      </div>

      <form
        style={{ display: "flex", flexWrap: "wrap", gap: 10, marginBottom: 20 }}
        onSubmit={(e) => {
          e.preventDefault();
          loadList(query, dept);
        }}
      >
        <input
          className="input"
          style={{ flex: 1, minWidth: 220 }}
          placeholder="Search by researcher name, topic, or bio..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select className="select" style={{ width: 170 }} value={dept} onChange={(e) => setDept(e.target.value)}>
          <option value="">All Departments</option>
          {["CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"].map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
        <button type="submit" className="btn-primary">
          Search
        </button>
        {(query || dept) && (
          <button
            type="button"
            className="btn-ghost"
            onClick={() => {
              setQuery("");
              setDept("");
              loadList("", "");
            }}
          >
            Clear
          </button>
        )}
      </form>

      {loading ? (
        <div className="card">Loading researchers...</div>
      ) : researchers.length === 0 ? (
        <div className="card">
          <h4 style={{ margin: "0 0 6px" }}>No matching researchers found</h4>
          <p className="page-sub">Try clearing your search query or switching department filters.</p>
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(290px, 1fr))", gap: 14 }}>
          {researchers.map((m) => (
            <div key={m.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
                <div>
                  <button
                    type="button"
                    className="post-author-btn"
                    style={{ fontSize: 15.5 }}
                    onClick={() => onSelectMemberId?.(m.id)}
                  >
                    {m.name}
                  </button>
                  <div className="page-sub" style={{ fontSize: 12 }}>
                    {m.department} · {m.role}
                  </div>
                </div>
                {!m.is_self && (
                  <button
                    type="button"
                    className={m.is_following ? "btn-secondary" : "btn-primary"}
                    style={{ padding: "5px 11px", fontSize: 12 }}
                    disabled={followBusyId === m.id}
                    onClick={() => toggleFollow(m)}
                  >
                    {m.is_following ? "Following" : "Follow"}
                  </button>
                )}
              </div>

              <p className="page-sub" style={{ fontSize: 12.8 }}>
                {m.bio || "Researcher at XYZ University."}
              </p>

              <div className="tag-row" style={{ marginBottom: 0 }}>
                {(m.interests || []).slice(0, 4).map((tag, idx) => (
                  <span key={idx} className="tag-pill">
                    {tag}
                  </span>
                ))}
              </div>

              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: "auto" }}>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  onClick={() => (onOpenFullProfile ? onOpenFullProfile(m.user_id || String(m.id)) : onSelectMemberId?.(m.id))}
                >
                  View Profile
                </button>
                {!m.is_self && m.user_id && (
                  <button
                    type="button"
                    className="btn-ghost"
                    style={{ padding: "5px 10px", fontSize: 12 }}
                    onClick={() => onStartMessage?.(m.user_id)}
                  >
                    💬 Message
                  </button>
                )}
                <button
                  type="button"
                  className="btn-ghost"
                  style={{ padding: "5px 8px", fontSize: 12 }}
                  onClick={() =>
                    onShareItem?.({
                      content_type: "profile",
                      content_id: m.user_id || String(m.id),
                      user_id: m.user_id,
                      title: `${m.name} (${m.department})`,
                      subtitle: m.bio || `${m.role} at XYZ University`,
                    })
                  }
                >
                  ↗ Share
                </button>
              </div>
              <div className="page-sub" style={{ fontSize: 12 }}>
                {m.followers_count} followers · {m.posts_count} posts{m.friends_count ? ` · ${m.friends_count} friends` : ""}
              </div>
            </div>
          ))}
        </div>
      )}

      {(selectedMemberId && (detailLoading || detail)) && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && onSelectMemberId?.(null)}>
          <div className="modal-panel modal-panel-wide">
            {detailLoading && !detail ? (
              <div className="modal-head">
                <h2>Loading Researcher Profile...</h2>
                <button type="button" className="btn-ghost" onClick={() => onSelectMemberId?.(null)}>
                  ✕
                </button>
              </div>
            ) : (
              detail && (
                <>
                  <div className="modal-head">
                    <div>
                      <h2>{detail.name}</h2>
                      <p className="page-sub">
                        {detail.department} · {detail.role} · {detail.email}
                      </p>
                    </div>
                    <div style={{ display: "flex", gap: 8 }}>
                      {onOpenFullProfile && (
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => {
                            const target = detail.user_id || String(detail.id);
                            onSelectMemberId?.(null);
                            onOpenFullProfile(target);
                          }}
                        >
                          Full Profile ↗
                        </button>
                      )}
                      {!detail.is_self && (
                        <button
                          type="button"
                          className={detail.is_following ? "btn-secondary" : "btn-primary"}
                          disabled={followBusyId === detail.id}
                          onClick={() => toggleFollow(detail)}
                        >
                          {detail.is_following ? "Unfollow" : "Follow Researcher"}
                        </button>
                      )}
                      <button type="button" className="btn-ghost" onClick={() => onSelectMemberId?.(null)}>
                        ✕
                      </button>
                    </div>
                  </div>

                  <p style={{ color: "#dce2f0" }}>{detail.bio}</p>
                  {(detail.homepage_url || detail.publications_url) && (
                    <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 10 }}>
                      {detail.homepage_url && (
                        <a
                          href={detail.homepage_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="btn-secondary"
                          style={{ padding: "5px 10px", fontSize: 12 }}
                        >
                          🌐 Profile Homepage ↗
                        </a>
                      )}
                      {detail.publications_url && (
                        <a
                          href={detail.publications_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="btn-secondary"
                          style={{ padding: "5px 10px", fontSize: 12 }}
                        >
                          🎓 Publications / Scholar Link ↗
                        </a>
                      )}
                    </div>
                  )}
                  <div className="tag-row">
                    {(detail.interests || []).map((i, idx) => (
                      <span key={idx} className="tag-pill">
                        {i}
                      </span>
                    ))}
                  </div>
                  <p className="page-sub" style={{ marginBottom: 14 }}>
                    <strong>{detail.followers_count}</strong> followers · <strong>{detail.following_count}</strong> following ·{" "}
                    <strong>{detail.posts_count}</strong> posts
                  </p>

                  {Array.isArray(detail.collaborators) && detail.collaborators.length > 0 && (
                    <div style={{ marginBottom: 14 }}>
                      <h4 style={{ margin: "6px 0 8px" }}>Collaborators &amp; Network Connections</h4>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                        {detail.collaborators.map((c) => (
                          <button
                            key={c.id}
                            type="button"
                            className="tag-pill"
                            style={{ cursor: "pointer" }}
                            onClick={() => onSelectMemberId?.(c.id)}
                          >
                            {c.name} ({c.department}{c.shared_papers > 0 ? ` · ${c.shared_papers} shared` : ""})
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {Array.isArray(detail.saved_public_papers) && detail.saved_public_papers.length > 0 && (
                    <div style={{ marginBottom: 14 }}>
                      <h4 style={{ margin: "6px 0 8px" }}>Library Papers Saved</h4>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                        {detail.saved_public_papers.map((sp) => (
                          <button
                            key={sp.id}
                            type="button"
                            className="paper-attach-pill"
                            style={{ marginBottom: 0 }}
                            onClick={() => {
                              onSelectMemberId?.(null);
                              onOpenPaper?.(sp.id);
                            }}
                          >
                            📄 {sp.title?.slice(0, 56)} ({sp.published_year || "n/a"})
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  <h4 style={{ margin: "10px 0" }}>Recent Posts</h4>
                  <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    {(detail.recent_posts || []).map((p) => (
                      <div key={p.id} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                        <button
                          type="button"
                          className="post-title"
                          style={{ fontSize: 14.5, margin: "0 0 4px" }}
                          onClick={() => {
                            onSelectMemberId?.(null);
                            onOpenPost?.(p.id);
                          }}
                        >
                          {p.title}
                        </button>
                        <div className="page-sub" style={{ fontSize: 12 }}>
                          {formatRelativeDate(p.created_at)} · ▲ {p.upvotes} · 💬 {p.comment_count || 0}
                        </div>
                        {p.paper_id && (
                          <button
                            type="button"
                            className="btn-ghost"
                            style={{ marginTop: 6 }}
                            onClick={() => {
                              onSelectMemberId?.(null);
                              onOpenPaper?.(p.paper_id);
                            }}
                          >
                            Open Linked Paper: {p.paper_title} ↗
                          </button>
                        )}
                      </div>
                    ))}
                    {(detail.recent_posts || []).length === 0 && <p className="page-sub">No posts yet.</p>}
                  </div>
                </>
              )
            )}
          </div>
        </div>
      )}
    </div>
  );
}
