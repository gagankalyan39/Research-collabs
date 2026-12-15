import React, { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, copyTextToClipboard, formatRelativeDate } from "../api";
import { PostDetailModal } from "./PostDetailModal";

const FEED_SECTIONS = [
  { id: "for_you", label: "For You" },
  { id: "following", label: "Following" },
  { id: "latest", label: "Latest" },
  { id: "trending", label: "Trending" },
  { id: "saved", label: "Saved Posts" },
  { id: "related", label: "Related Research" },
  { id: "not_interested", label: "Not Interested" },
];

export function FeedView({
  user,
  initialPostId,
  onClearInitialPost,
  onOpenPaper,
  onAskPaper,
  onOpenResearcher,
  onShareItem,
  notify,
}) {
  const [section, setSection] = useState("for_you");
  const [search, setSearch] = useState("");
  const [posts, setPosts] = useState([]);
  const [totalPosts, setTotalPosts] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [suggested, setSuggested] = useState([]);
  const [activePostId, setActivePostId] = useState(null);
  const [copiedPostId, setCopiedPostId] = useState(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [interests, setInterests] = useState([]);
  const [docs, setDocs] = useState([]);
  const [newTitle, setNewTitle] = useState("");
  const [newBody, setNewBody] = useState("");
  const [newDept, setNewDept] = useState(user?.department || "CSE");
  const [newTags, setNewTags] = useState("");
  const [newInterestIds, setNewInterestIds] = useState(new Set());
  const [newPaperId, setNewPaperId] = useState("");
  const [newLinkUrl, setNewLinkUrl] = useState("");
  const [followedTopics, setFollowedTopics] = useState(new Set());
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState("");

  const deptList = ["CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"];
  const postDepts = newDept && !deptList.includes(newDept) ? [...deptList, newDept] : deptList;

  const loadFeed = async (sec = section, q = search, appendOffset = 0) => {
    if (appendOffset === 0) setLoading(true);
    else setLoadingMore(true);
    setError("");
    try {
      const qs = new URLSearchParams({ section: sec, limit: "25", offset: String(appendOffset) });
      if (q.trim()) qs.set("q", q.trim());
      const res = await apiGet(`/feed?${qs.toString()}`);
      const batch = Array.isArray(res?.items) ? res.items : [];
      setTotalPosts(Number(res?.total || batch.length));
      setPosts((prev) => (appendOffset === 0 ? batch : [...prev, ...batch]));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    if (initialPostId) {
      setActivePostId(initialPostId);
      onClearInitialPost?.();
    }
  }, [initialPostId]);

  const loadSuggested = async () => {
    try {
      const rows = await apiGet("/researchers/suggested?limit=6");
      setSuggested(Array.isArray(rows) ? rows : []);
    } catch {
      setSuggested([]);
    }
  };

  useEffect(() => {
    loadFeed(section, search);
  }, [section]);

  useEffect(() => {
    loadSuggested();
    apiGet("/interests").then((r) => setInterests(Array.isArray(r) ? r : [])).catch(() => {});
    apiGet("/documents?limit=250").then((r) => setDocs(Array.isArray(r) ? r : [])).catch(() => {});
    apiGet("/users/me/topics")
      .then((rows) => setFollowedTopics(new Set((Array.isArray(rows) ? rows : []).map((x) => String(x.topic).toLowerCase()))))
      .catch(() => {});
  }, []);

  const handleToggleTopicFollow = async (rawTag) => {
    const clean = String(rawTag || "").trim().toLowerCase();
    if (clean.length < 2) return;
    const isFollowed = followedTopics.has(clean);
    try {
      const res = isFollowed
        ? await apiDelete(`/users/me/topics/follow?topic=${encodeURIComponent(clean)}`)
        : await apiPost("/users/me/topics/follow", { topic: clean });
      setFollowedTopics(
        new Set((res?.followed_topics || []).map((x) => String(x.topic).toLowerCase()))
      );
      notify?.(isFollowed ? `Unfollowed #${clean}` : `Following topic #${clean}`);
      if (section === "following") loadFeed("following", search);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleUpvote = async (post) => {
    try {
      const res = post.user_upvoted
        ? await apiDelete(`/posts/${post.id}/upvote`)
        : await apiPost(`/posts/${post.id}/upvote`);
      setPosts((prev) =>
        prev.map((p) => (p.id === post.id ? { ...p, user_upvoted: res.upvoted, upvotes: res.upvotes } : p))
      );
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleSave = async (post) => {
    try {
      const res = post.user_saved
        ? await apiDelete(`/posts/${post.id}/save`)
        : await apiPost(`/posts/${post.id}/save`);
      setPosts((prev) => {
        if (section === "saved" && !res.saved) {
          return prev.filter((p) => p.id !== post.id);
        }
        return prev.map((p) => (p.id === post.id ? { ...p, user_saved: res.saved } : p));
      });
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleShare = async (post) => {
    try {
      const shareUrl = `${window.location.origin}/feed?post=${post.id}`;
      const copied = await copyTextToClipboard(shareUrl);
      const res = await apiPost(`/posts/${post.id}/share`);
      setPosts((prev) =>
        prev.map((p) => (p.id === post.id ? { ...p, share_count: res.share_count } : p))
      );
      setCopiedPostId(post.id);
      setTimeout(() => setCopiedPostId((curr) => (curr === post.id ? null : curr)), 2500);
      notify?.(copied ? "Share link copied to clipboard!" : `Share recorded: ${shareUrl}`);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleHideToggle = async (post) => {
    try {
      if (section === "not_interested" || post.user_hidden) {
        await apiDelete(`/posts/${post.id}/hide`);
        setPosts((prev) => prev.filter((p) => p.id !== post.id));
        setTotalPosts((t) => Math.max(0, t - 1));
        notify?.("Restored post to your feed preferences.");
      } else {
        await apiPost(`/posts/${post.id}/hide`, { reason: "Not interested" });
        setPosts((prev) => prev.filter((p) => p.id !== post.id));
        setTotalPosts((t) => Math.max(0, t - 1));
        notify?.("Marked Not Interested — your feed weights updated.");
      }
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleFollowSuggested = async (member) => {
    try {
      const res = member.is_following
        ? await apiDelete(`/researchers/${member.id}/follow`)
        : await apiPost(`/researchers/${member.id}/follow`);
      setSuggested((prev) =>
        prev.map((m) =>
          m.id === member.id ? { ...m, is_following: res.following, followers_count: res.followers_count } : m
        )
      );
      if (section === "following") loadFeed("following", search);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleCreatePost = async (e) => {
    e.preventDefault();
    if (creating) return;
    setCreateError("");
    setCreating(true);
    try {
      const tags = newTags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const created = await apiPost("/posts", {
        title: newTitle.trim(),
        body: newBody.trim(),
        department: newDept,
        tags,
        interest_ids: Array.from(newInterestIds),
        paper_id: newPaperId ? Number(newPaperId) : null,
        link_url: newLinkUrl.trim() || null,
      });
      setPosts((prev) => [created, ...prev]);
      setTotalPosts((t) => t + 1);
      setCreateOpen(false);
      setNewTitle("");
      setNewBody("");
      setNewTags("");
      setNewPaperId("");
      setNewLinkUrl("");
      setNewInterestIds(new Set());
      notify?.("Research post published!");
    } catch (err) {
      setCreateError(err.message);
      notify?.(`Failed to publish post: ${err.message}`);
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>Personalized Research Feed</h1>
          <p className="page-sub">
            Ranked independently for {user?.full_name} across interests, reading activity, saves, and followed researchers.
          </p>
        </div>
        <button
          type="button"
          className="btn-primary"
          onClick={() => {
            setCreateError("");
            setCreateOpen(true);
          }}
        >
          ＋ Create Research Post
        </button>
      </div>

      <div className="tabs-row">
        {FEED_SECTIONS.map((s) => (
          <button
            key={s.id}
            type="button"
            className={`tab-chip ${section === s.id ? "active" : ""}`}
            onClick={() => setSection(s.id)}
          >
            {s.label}
          </button>
        ))}
      </div>

      <form
        style={{ display: "flex", gap: 10, marginBottom: 18 }}
        onSubmit={(e) => {
          e.preventDefault();
          loadFeed(section, search);
        }}
      >
        <input
          className="input"
          placeholder="Search posts by topic, methodology, title, or department..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button type="submit" className="btn-secondary">
          Search
        </button>
        {search && (
          <button
            type="button"
            className="btn-ghost"
            onClick={() => {
              setSearch("");
              loadFeed(section, "");
            }}
          >
            Clear
          </button>
        )}
      </form>

      <div className="feed-layout">
        <div>
          {loading && <div className="card">Loading your personalized feed...</div>}
          {error && <div className="alert alert-error">{error}</div>}
          {!loading && posts.length === 0 && (
            <div className="card">
              <h4 style={{ margin: "0 0 6px" }}>No posts in "{FEED_SECTIONS.find((x) => x.id === section)?.label}"</h4>
              <p className="page-sub">
                {section === "following"
                  ? "Follow researchers on the right rail or Researchers page to see their updates here."
                  : section === "saved"
                  ? "Bookmark any research post to save it for later reading."
                  : "Try clearing your search filter or publish the first note."}
              </p>
            </div>
          )}

          {posts.map((post) => (
            <article key={post.id} className="post-card">
              <div className="post-top">
                <div className="post-author-row">
                  <button
                    type="button"
                    className="post-author-btn"
                    onClick={() => onOpenResearcher?.(post.author_id)}
                  >
                    {post.author_name}
                  </button>
                  <span className="tag-pill">{post.department}</span>
                  <span>{post.author_role}</span>
                  <span>· {formatRelativeDate(post.created_at)}</span>
                </div>
                {post.is_owner && <span className="tag-pill">Your post</span>}
              </div>

              {post.why_recommended && section !== "not_interested" && (
                <div className="why-pill">{post.why_recommended}</div>
              )}

              <div>
                <button
                  type="button"
                  className="post-title"
                  onClick={() => setActivePostId(post.id)}
                >
                  {post.title}
                </button>
              </div>

              <p className="post-excerpt">
                {post.body?.length > 260 ? `${post.body.slice(0, 260)}...` : post.body}
              </p>

              {(post.post_interests?.length > 0 || post.tags?.length > 0) && (
                <div className="tag-row">
                  {(post.post_interests || []).slice(0, 3).map((pi) => (
                    <span key={`pi-${pi.id}`} className="tag-pill" style={{ color: "#f6d57a" }}>
                      {pi.name}
                    </span>
                  ))}
                  {(post.tags || []).slice(0, 4).map((tag, idx) => {
                    const cleanTag = String(tag).trim().toLowerCase();
                    const isFollowed = followedTopics.has(cleanTag);
                    return (
                      <button
                        key={`tag-${idx}`}
                        type="button"
                        className="tag-pill"
                        style={{
                          cursor: "pointer",
                          borderColor: isFollowed ? "var(--gold)" : undefined,
                          color: isFollowed ? "var(--gold)" : undefined,
                        }}
                        onClick={() => handleToggleTopicFollow(cleanTag)}
                        title={isFollowed ? `Unfollow #${cleanTag}` : `Follow topic #${cleanTag}`}
                      >
                        {isFollowed ? "✓ " : ""}#{tag}
                      </button>
                    );
                  })}
                </div>
              )}

              {post.link_url && (
                <div style={{ marginBottom: 10 }}>
                  <a
                    href={post.link_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="paper-attach-pill"
                    style={{ display: "inline-flex", marginBottom: 0 }}
                  >
                    <span>🔗 Reference: {post.link_url.slice(0, 72)}{post.link_url.length > 72 ? "..." : ""}</span>
                    <span>Open ↗</span>
                  </a>
                </div>
              )}

              {post.paper_id && (
                <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8, marginBottom: 12 }}>
                  <button
                    type="button"
                    className="paper-attach-pill"
                    style={{ marginBottom: 0 }}
                    onClick={() => onOpenPaper?.(post.paper_id)}
                  >
                    <span>📄 {post.paper_title}</span>
                    <span>View PDF ↗</span>
                  </button>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={() => onAskPaper?.(post.paper_id)}
                  >
                    Ask AI Assistant ✦
                  </button>
                </div>
              )}

              <div className="post-actions">
                <button
                  type="button"
                  className={`act-btn ${post.user_upvoted ? "active" : ""}`}
                  onClick={() => handleUpvote(post)}
                >
                  ▲ {post.upvotes}
                </button>
                <button
                  type="button"
                  className="act-btn"
                  onClick={() => setActivePostId(post.id)}
                >
                  💬 {post.comment_count || 0}
                </button>
                <button
                  type="button"
                  className={`act-btn ${post.user_saved ? "active" : ""}`}
                  onClick={() => handleSave(post)}
                >
                  🔖 {post.user_saved ? "Saved" : "Save"}
                </button>
                <button
                  type="button"
                  className="act-btn"
                  onClick={() =>
                    onShareItem
                      ? onShareItem({
                          content_type: "post",
                          content_id: String(post.id),
                          post_id: post.id,
                          title: post.title,
                          subtitle: `${post.author_name} · ${post.department}`,
                        })
                      : handleShare(post)
                  }
                >
                  {copiedPostId === post.id ? "✓ Link copied" : `↗ Share (${post.share_count || 0})`}
                </button>
                <button type="button" className="btn-ghost" onClick={() => handleHideToggle(post)}>
                  {section === "not_interested" ? "Restore" : "Not interested"}
                </button>
              </div>
            </article>
          ))}

          {!loading && posts.length > 0 && posts.length < totalPosts && (
            <div style={{ display: "flex", justifyContent: "center", marginTop: 10 }}>
              <button
                type="button"
                className="btn-secondary"
                disabled={loadingMore}
                onClick={() => loadFeed(section, search, posts.length)}
              >
                {loadingMore
                  ? "Loading more..."
                  : `Load More (${posts.length} of ${totalPosts})`}
              </button>
            </div>
          )}
        </div>

        <aside style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div className="card">
            <h3 style={{ margin: "0 0 10px", fontFamily: "var(--font-display)", fontSize: 16 }}>
              Suggested Researchers
            </h3>
            {suggested.length === 0 ? (
              <p className="page-sub">All suggested researchers followed or loading...</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {suggested.map((m) => (
                  <div
                    key={m.id}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      paddingBottom: 8,
                      borderBottom: "1px solid var(--border)",
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <button
                        type="button"
                        className="post-author-btn"
                        onClick={() => onOpenResearcher?.(m.id)}
                      >
                        {m.name}
                      </button>
                      <div className="page-sub" style={{ fontSize: 11.5 }}>
                        {m.department} · {m.followers_count} followers
                      </div>
                    </div>
                    <button
                      type="button"
                      className={m.is_following ? "btn-secondary" : "btn-primary"}
                      style={{ padding: "5px 10px", fontSize: 12 }}
                      onClick={() => handleFollowSuggested(m)}
                    >
                      {m.is_following ? "Following" : "Follow"}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </aside>
      </div>

      {createOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setCreateOpen(false)}>
          <div className="modal-panel modal-panel-wide">
            <div className="modal-head">
              <h2>Publish Research Post</h2>
              <button type="button" className="btn-ghost" onClick={() => setCreateOpen(false)}>
                ✕
              </button>
            </div>
            <form onSubmit={handleCreatePost}>
              <label className="field-label">Post Title</label>
              <input
                className="input"
                minLength={3}
                maxLength={240}
                placeholder="e.g., Benchmarking Hybrid pgvector + BM25 on XYZ University Library"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                required
              />
              <div className="form-grid-2">
                <div>
                  <label className="field-label">Department</label>
                  <select className="select" value={newDept} onChange={(e) => setNewDept(e.target.value)}>
                    {postDepts.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="field-label">Attach Accessible PDF (optional)</label>
                  <select className="select" value={newPaperId} onChange={(e) => setNewPaperId(e.target.value)}>
                    <option value="">None</option>
                    {docs.map((doc) => (
                      <option key={doc.id} value={doc.id}>
                        #{doc.id} {doc.title?.slice(0, 64)}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <label className="field-label">Body / Notes</label>
              <textarea
                rows={4}
                className="textarea"
                minLength={5}
                maxLength={10000}
                placeholder="Share insights, methodology takeaways, or questions..."
                value={newBody}
                onChange={(e) => setNewBody(e.target.value)}
                required
              />
              <label className="field-label">Research Interests (select topics)</label>
              <div className="tabs-row" style={{ marginBottom: 8 }}>
                {interests.map((it) => {
                  const active = newInterestIds.has(it.id);
                  return (
                    <button
                      key={it.id}
                      type="button"
                      className={`tab-chip ${active ? "active" : ""}`}
                      onClick={() =>
                        setNewInterestIds((prev) => {
                          const next = new Set(prev);
                          if (next.has(it.id)) next.delete(it.id);
                          else next.add(it.id);
                          return next;
                        })
                      }
                    >
                      {it.name}
                    </button>
                  );
                })}
              </div>
              <label className="field-label">Tags (comma-separated)</label>
              <input
                className="input"
                placeholder="rag, semantic-search, evaluation"
                value={newTags}
                onChange={(e) => setNewTags(e.target.value)}
              />
              <label className="field-label">Reference / Paper Link URL (optional)</label>
              <input
                className="input"
                type="url"
                maxLength={500}
                placeholder="https://arxiv.org/abs/... or https://doi.org/..."
                value={newLinkUrl}
                onChange={(e) => setNewLinkUrl(e.target.value)}
              />
              {createError && <div className="alert alert-error">{createError}</div>}
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
                <button type="button" className="btn-secondary" onClick={() => setCreateOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn-primary" disabled={creating}>
                  {creating ? "Publishing..." : "Publish Post"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {activePostId && (
        <PostDetailModal
          postId={activePostId}
          onClose={() => setActivePostId(null)}
          onPostUpdated={(upd) =>
            setPosts((prev) => {
              if (section === "saved" && !upd.user_saved) {
                return prev.filter((p) => p.id !== upd.id);
              }
              return prev.map((p) =>
                p.id === upd.id
                  ? { ...p, ...upd, why_recommended: upd.why_recommended ?? p.why_recommended }
                  : p
              );
            })
          }
          onPostDeleted={(delId) => {
            setPosts((prev) => prev.filter((p) => p.id !== delId));
            setTotalPosts((t) => Math.max(0, t - 1));
          }}
          onOpenPaper={onOpenPaper}
          onAskPaper={onAskPaper}
          onOpenResearcher={onOpenResearcher}
          notify={notify}
        />
      )}
    </div>
  );
}
