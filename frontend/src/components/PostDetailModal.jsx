import React, { useEffect, useMemo, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut, copyTextToClipboard, formatRelativeDate } from "../api";

function orderCommentsThreaded(comments) {
  if (!Array.isArray(comments) || comments.length === 0) return [];
  const childrenByParent = new Map();
  const idSet = new Set(comments.map((c) => c.id));
  const roots = [];
  for (const c of comments) {
    if (c.parent_comment_id && idSet.has(c.parent_comment_id)) {
      const list = childrenByParent.get(c.parent_comment_id) || [];
      list.push(c);
      childrenByParent.set(c.parent_comment_id, list);
    } else {
      roots.push(c);
    }
  }
  const ordered = [];
  const visit = (node, depth) => {
    ordered.push({ ...node, _depth: depth });
    const kids = childrenByParent.get(node.id) || [];
    for (const kid of kids) {
      visit(kid, Math.min(depth + 1, 3));
    }
  };
  for (const r of roots) visit(r, 0);
  return ordered;
}

export function PostDetailModal({
  postId,
  onClose,
  onPostUpdated,
  onPostDeleted,
  onOpenPaper,
  onAskPaper,
  onOpenResearcher,
  notify,
}) {
  const [post, setPost] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [commentBody, setCommentBody] = useState("");
  const [replyToId, setReplyToId] = useState(null);
  const [submittingComment, setSubmittingComment] = useState(false);
  const [editing, setEditing] = useState(false);
  const [savingEdit, setSavingEdit] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [editTitle, setEditTitle] = useState("");
  const [editBody, setEditBody] = useState("");
  const [editLinkUrl, setEditLinkUrl] = useState("");
  const [reporting, setReporting] = useState(false);
  const [reportReason, setReportReason] = useState("Irrelevant or off-topic content");
  const [reportingBusy, setReportingBusy] = useState(false);

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiGet(`/posts/${postId}`);
      setPost(data);
      setEditTitle(data.title || "");
      setEditBody(data.body || "");
      setEditLinkUrl(data.link_url || "");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (postId) {
      setEditing(false);
      setReporting(false);
      setReplyToId(null);
      load();
    }
  }, [postId]);

  const threadedComments = useMemo(() => orderCommentsThreaded(post?.comments || []), [post?.comments]);

  const handleUpvote = async () => {
    if (!post) return;
    try {
      const res = post.user_upvoted
        ? await apiDelete(`/posts/${post.id}/upvote`)
        : await apiPost(`/posts/${post.id}/upvote`);
      const updated = { ...post, user_upvoted: res.upvoted, upvotes: res.upvotes };
      setPost(updated);
      onPostUpdated?.(updated);
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    }
  };

  const handleSave = async () => {
    if (!post) return;
    try {
      const res = post.user_saved
        ? await apiDelete(`/posts/${post.id}/save`)
        : await apiPost(`/posts/${post.id}/save`);
      const updated = { ...post, user_saved: res.saved };
      setPost(updated);
      onPostUpdated?.(updated);
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    }
  };

  const handleShare = async () => {
    if (!post) return;
    try {
      const shareUrl = `${window.location.origin}/feed?post=${post.id}`;
      const copied = await copyTextToClipboard(shareUrl);
      const res = await apiPost(`/posts/${post.id}/share`);
      const updated = { ...post, share_count: res.share_count };
      setPost(updated);
      onPostUpdated?.(updated);
      notify?.(copied ? "Share link copied to clipboard!" : `Share recorded: ${shareUrl}`);
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    }
  };

  const handleComment = async (e) => {
    e.preventDefault();
    if (!commentBody.trim() || !post || submittingComment) return;
    setSubmittingComment(true);
    setError("");
    try {
      const created = await apiPost(`/posts/${post.id}/comments`, {
        body: commentBody.trim(),
        parent_comment_id: replyToId,
      });
      const updated = {
        ...post,
        comments: [...(post.comments || []), created],
        comment_count: (post.comment_count || 0) + 1,
      };
      setPost(updated);
      onPostUpdated?.(updated);
      setCommentBody("");
      setReplyToId(null);
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    } finally {
      setSubmittingComment(false);
    }
  };

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (!post || savingEdit) return;
    setSavingEdit(true);
    setError("");
    try {
      const updated = await apiPut(`/posts/${post.id}`, {
        title: editTitle.trim(),
        body: editBody.trim(),
        link_url: editLinkUrl.trim() || "",
      });
      setPost(updated);
      onPostUpdated?.(updated);
      setEditing(false);
      notify?.("Post updated.");
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDelete = async () => {
    if (!post || deleting) return;
    setDeleting(true);
    try {
      await apiDelete(`/posts/${post.id}`);
      onPostDeleted?.(post.id);
      onClose();
      notify?.("Post deleted.");
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    } finally {
      setDeleting(false);
    }
  };

  const handleReport = async () => {
    if (!post || reportingBusy) return;
    setReportingBusy(true);
    try {
      await apiPost(`/posts/${post.id}/report`, { reason: reportReason });
      notify?.("Post reported. It has been removed from your main feed.");
      onPostDeleted?.(post.id);
      onClose();
    } catch (err) {
      setError(err.message);
      notify?.(err.message);
    } finally {
      setReportingBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal-panel modal-panel-wide">
        <div className="modal-head">
          <h2>Research Discussion</h2>
          <button type="button" className="btn-ghost" onClick={onClose}>
            ✕ Close
          </button>
        </div>

        {loading && <p className="page-sub">Loading discussion...</p>}
        {error && <div className="alert alert-error">{error}</div>}

        {post && (
          <>
            <div className="post-author-row" style={{ marginBottom: 10 }}>
              <button
                type="button"
                className="post-author-btn"
                onClick={() => {
                  onClose();
                  onOpenResearcher?.(post.author_id);
                }}
              >
                {post.author_name}
              </button>
              <span className="tag-pill">{post.author_department}</span>
              <span>{post.author_role}</span>
              <span>· {formatRelativeDate(post.created_at)}</span>
            </div>

            {editing ? (
              <form onSubmit={handleSaveEdit} style={{ marginBottom: 14 }}>
                <label className="field-label">Title</label>
                <input
                  className="input"
                  minLength={3}
                  maxLength={240}
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  required
                />
                <label className="field-label">Body</label>
                <textarea
                  rows={5}
                  className="textarea"
                  minLength={5}
                  maxLength={10000}
                  value={editBody}
                  onChange={(e) => setEditBody(e.target.value)}
                  required
                />
                <label className="field-label">Reference / External Link URL (optional)</label>
                <input
                  className="input"
                  type="url"
                  maxLength={500}
                  placeholder="https://arxiv.org/abs/... or https://doi.org/..."
                  value={editLinkUrl}
                  onChange={(e) => setEditLinkUrl(e.target.value)}
                />
                <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                  <button type="submit" className="btn-primary" disabled={savingEdit}>
                    {savingEdit ? "Saving..." : "Save Changes"}
                  </button>
                  <button type="button" className="btn-secondary" onClick={() => setEditing(false)}>
                    Cancel
                  </button>
                </div>
              </form>
            ) : (
              <>
                <h3 style={{ margin: "4px 0 10px", fontFamily: "var(--font-display)" }}>{post.title}</h3>
                <p style={{ lineHeight: 1.7, color: "#dce2f0", whiteSpace: "pre-wrap" }}>{post.body}</p>
              </>
            )}

            {post.link_url && (
              <div style={{ margin: "10px 0" }}>
                <a
                  href={post.link_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="paper-attach-pill"
                  style={{ display: "inline-flex" }}
                >
                  <span>🔗 Attached Link: {post.link_url}</span>
                  <span>Open ↗</span>
                </a>
              </div>
            )}

            {post.paper_id && (
              <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8, margin: "12px 0" }}>
                <button
                  type="button"
                  className="paper-attach-pill"
                  style={{ marginBottom: 0 }}
                  onClick={() => {
                    onClose();
                    onOpenPaper?.(post.paper_id);
                  }}
                >
                  <span>📄 Linked Paper: {post.paper_title}</span>
                  <span>({post.paper_page_count} pages) · Open PDF ↗</span>
                </button>
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => {
                    onClose();
                    onAskPaper?.(post.paper_id);
                  }}
                >
                  Ask AI Assistant ✦
                </button>
              </div>
            )}

            <div className="post-actions" style={{ marginBottom: 16 }}>
              <button type="button" className={`act-btn ${post.user_upvoted ? "active" : ""}`} onClick={handleUpvote}>
                ▲ Upvote ({post.upvotes})
              </button>
              <button type="button" className={`act-btn ${post.user_saved ? "active" : ""}`} onClick={handleSave}>
                🔖 {post.user_saved ? "Saved" : "Save"}
              </button>
              <button type="button" className="act-btn" onClick={handleShare}>
                ↗ Share ({post.share_count || 0})
              </button>
              {post.is_owner && !editing && (
                <>
                  <button type="button" className="btn-secondary" onClick={() => setEditing(true)}>
                    Edit Post
                  </button>
                  <button type="button" className="btn-danger" disabled={deleting} onClick={handleDelete}>
                    {deleting ? "Deleting..." : "Delete Post"}
                  </button>
                </>
              )}
              {!post.is_owner && (
                <button type="button" className="btn-ghost" onClick={() => setReporting((r) => !r)}>
                  ⚑ Report
                </button>
              )}
            </div>

            {reporting && (
              <div className="card" style={{ marginBottom: 14 }}>
                <label className="field-label">Reason for reporting</label>
                <div style={{ display: "flex", gap: 8 }}>
                  <input
                    className="input"
                    minLength={2}
                    maxLength={160}
                    value={reportReason}
                    onChange={(e) => setReportReason(e.target.value)}
                  />
                  <button type="button" className="btn-danger" disabled={reportingBusy} onClick={handleReport}>
                    {reportingBusy ? "Reporting..." : "Submit Report"}
                  </button>
                </div>
              </div>
            )}

            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 14 }}>
              <h4 style={{ margin: "0 0 10px" }}>Comments ({(post.comments || []).length})</h4>
              <form onSubmit={handleComment} style={{ marginBottom: 14 }}>
                {replyToId && (
                  <div className="page-sub" style={{ marginBottom: 6 }}>
                    Replying to comment #{replyToId}{" "}
                    <button type="button" className="btn-ghost" onClick={() => setReplyToId(null)}>
                      Cancel
                    </button>
                  </div>
                )}
                <div style={{ display: "flex", gap: 8 }}>
                  <input
                    className="input"
                    placeholder="Add an academic comment or replication note..."
                    value={commentBody}
                    onChange={(e) => setCommentBody(e.target.value)}
                  />
                  <button type="submit" className="btn-primary" disabled={submittingComment || !commentBody.trim()}>
                    {submittingComment ? "Posting..." : "Comment"}
                  </button>
                </div>
              </form>

              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {threadedComments.map((c) => (
                  <div
                    key={c.id}
                    className="card"
                    style={{
                      padding: 12,
                      marginLeft: c._depth * 22,
                      background: c._depth > 0 ? "var(--bg)" : "var(--surface-2)",
                    }}
                  >
                    <div className="post-author-row" style={{ marginBottom: 4 }}>
                      <strong style={{ color: "var(--text)" }}>{c.author_name}</strong>
                      <span>{c.author_department}</span>
                      <span>· {formatRelativeDate(c.created_at)}</span>
                    </div>
                    <div style={{ fontSize: 13.5, lineHeight: 1.5 }}>{c.body}</div>
                    <button
                      type="button"
                      className="btn-ghost"
                      style={{ marginTop: 4 }}
                      onClick={() => setReplyToId(c.id)}
                    >
                      Reply
                    </button>
                  </div>
                ))}
                {threadedComments.length === 0 && (
                  <p className="page-sub">No comments yet. Start the discussion above.</p>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
