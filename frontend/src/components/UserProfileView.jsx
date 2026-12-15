import React, { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, formatRelativeDate } from "../api";

export function UserProfileView({
  targetUserId,
  currentUser,
  onOpenSettings,
  onOpenMessageUser,
  onOpenPaper,
  onOpenPost,
  onOpenProfile,
  onShareItem,
  notify,
}) {
  const [profile, setProfile] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [subTab, setSubTab] = useState("publications"); // publications | posts | friends | network
  const [busyAction, setBusyAction] = useState("");

  // Add publication form (owner only)
  const [pubTitle, setPubTitle] = useState("");
  const [pubAuthors, setPubAuthors] = useState("");
  const [pubVenue, setPubVenue] = useState("");
  const [pubYear, setPubYear] = useState("");
  const [pubDoi, setPubDoi] = useState("");
  const [pubUrl, setPubUrl] = useState("");
  const [addingPub, setAddingPub] = useState(false);

  const effectiveId = targetUserId || currentUser?.user_id || "me";

  const loadProfile = async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiGet(`/users/${encodeURIComponent(effectiveId)}/profile`);
      setProfile(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadProfile();
  }, [effectiveId]);

  const handleFollowToggle = async () => {
    if (!profile?.member_id || busyAction) return;
    setBusyAction("follow");
    try {
      if (profile.is_following) {
        await apiDelete(`/researchers/${profile.member_id}/follow`);
        notify?.(`Unfollowed ${profile.full_name}`);
      } else {
        await apiPost(`/researchers/${profile.member_id}/follow`, {});
        notify?.(`Following ${profile.full_name}`);
      }
      await loadProfile();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setBusyAction("");
    }
  };

  const handleFriendAction = async () => {
    if (!profile?.user_id || busyAction) return;
    setBusyAction("friend");
    try {
      if (profile.is_friend) {
        await apiDelete(`/friends/${profile.user_id}`);
        notify?.(`Removed ${profile.full_name} from friends.`);
      } else if (profile.friend_request_status === "sent_pending" && profile.friend_request_id) {
        await apiDelete(`/friends/requests/${profile.friend_request_id}`);
        notify?.("Cancelled friend request.");
      } else if (profile.friend_request_status === "received_pending" && profile.friend_request_id) {
        await apiPost(`/friends/requests/${profile.friend_request_id}/accept`, {});
        notify?.(`Accepted friend request from ${profile.full_name}!`);
      } else {
        await apiPost(`/friends/requests/${profile.user_id}`, { message: "Let's collaborate on Research Commons for XYZ University!" });
        notify?.(`Friend request sent to ${profile.full_name}!`);
      }
      await loadProfile();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setBusyAction("");
    }
  };

  const handleBlockToggle = async () => {
    if (!profile?.user_id || busyAction) return;
    setBusyAction("block");
    try {
      if (profile.is_blocked_by_viewer) {
        await apiDelete(`/users/${profile.user_id}/block`);
        notify?.(`Unblocked ${profile.full_name}.`);
      } else {
        await apiPost(`/users/${profile.user_id}/block`, {});
        notify?.(`Blocked ${profile.full_name}.`);
      }
      await loadProfile();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setBusyAction("");
    }
  };

  const handleAddPublication = async (e) => {
    e.preventDefault();
    if (!pubTitle.trim() || addingPub) return;
    setAddingPub(true);
    try {
      await apiPost("/users/me/publications", {
        title: pubTitle.trim(),
        authors: pubAuthors.split(",").map((x) => x.trim()).filter(Boolean),
        venue: pubVenue.trim() || null,
        published_year: pubYear.trim() ? Number(pubYear.trim()) : null,
        doi: pubDoi.trim() || null,
        url: pubUrl.trim() || null,
      });
      setPubTitle("");
      setPubAuthors("");
      setPubVenue("");
      setPubYear("");
      setPubDoi("");
      setPubUrl("");
      notify?.("Publication added to your researcher profile!");
      await loadProfile();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setAddingPub(false);
    }
  };

  const handleDeletePublication = async (pubId) => {
    try {
      await apiDelete(`/users/me/publications/${pubId}`);
      notify?.("Publication removed.");
      await loadProfile();
    } catch (err) {
      notify?.(err.message);
    }
  };

  if (loading) {
    return (
      <div className="page-container">
        <div className="card"><p className="page-sub">Loading researcher profile...</p></div>
      </div>
    );
  }

  if (error || !profile) {
    return (
      <div className="page-container">
        <div className="alert alert-error">{error || "Researcher profile not found."}</div>
      </div>
    );
  }

  const initials = String(profile.full_name || "CU")
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || "")
    .join("") || "CU";

  return (
    <div className="page-container">
      {/* Header Banner Card */}
      <div className="card" style={{ marginBottom: 18 }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 18, alignItems: "flex-start", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 16, alignItems: "flex-start", flex: "1 1 340px" }}>
            {profile.avatar_url ? (
              <img
                src={profile.avatar_url}
                alt={profile.full_name}
                className="profile-avatar-lg"
              />
            ) : (
              <div className="profile-avatar-lg profile-avatar-fallback">{initials}</div>
            )}

            <div style={{ flex: 1 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <h1 style={{ margin: 0, fontSize: 22 }}>{profile.full_name}</h1>
                <span className="tag-pill">{profile.role}</span>
                <span className="tag-pill">{profile.department}</span>
                {profile.batch_year && <span className="tag-pill">Batch {profile.batch_year}</span>}
              </div>

              <p className="page-sub" style={{ margin: "6px 0", fontSize: 13 }}>
                {profile.email_visible && profile.email ? `${profile.email} · ` : ""}
                {profile.joined_at ? `Joined ${new Date(profile.joined_at).toLocaleDateString()}` : "XYZ University"}
              </p>

              <p style={{ margin: "8px 0", color: "var(--text)" }}>
                {profile.bio || "Researcher at XYZ University."}
              </p>

              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 8 }}>
                {profile.homepage_url && (
                  <a href={profile.homepage_url} target="_blank" rel="noopener noreferrer" className="btn-secondary" style={{ fontSize: 12, padding: "5px 10px" }}>
                    🌐 Personal Website ↗
                  </a>
                )}
                {profile.publications_url && (
                  <a href={profile.publications_url} target="_blank" rel="noopener noreferrer" className="btn-secondary" style={{ fontSize: 12, padding: "5px 10px" }}>
                    🎓 Google Scholar / Publications ↗
                  </a>
                )}
              </div>
            </div>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {profile.is_self ? (
              <button type="button" className="btn-primary" onClick={() => onOpenSettings?.()}>
                ✎ Edit Profile &amp; Photo
              </button>
            ) : (
              <>
                {profile.user_id && !profile.is_blocked_by_viewer && !profile.has_blocked_viewer && (
                  <button
                    type="button"
                    className={profile.is_friend || profile.friend_request_status === "sent_pending" ? "btn-secondary" : "btn-primary"}
                    disabled={busyAction === "friend" || (!profile.can_friend_request && !profile.is_friend && profile.friend_request_status === "none")}
                    onClick={handleFriendAction}
                  >
                    {profile.is_friend
                      ? "✓ Friends (Unfriend)"
                      : profile.friend_request_status === "sent_pending"
                      ? "Cancel Request"
                      : profile.friend_request_status === "received_pending"
                      ? "Accept Friend Request"
                      : "Add Friend"}
                  </button>
                )}
                {profile.member_id && (
                  <button
                    type="button"
                    className={profile.is_following ? "btn-secondary" : "btn-ghost"}
                    disabled={busyAction === "follow"}
                    onClick={handleFollowToggle}
                  >
                    {profile.is_following ? "Following" : "+ Follow"}
                  </button>
                )}
                {profile.user_id && profile.can_message && (
                  <button type="button" className="btn-secondary" onClick={() => onOpenMessageUser?.(profile.user_id)}>
                    💬 Message
                  </button>
                )}
                {profile.user_id && (
                  <button type="button" className="btn-ghost" disabled={busyAction === "block"} onClick={handleBlockToggle}>
                    {profile.is_blocked_by_viewer ? "Unblock" : "Block"}
                  </button>
                )}
              </>
            )}
            <button
              type="button"
              className="btn-ghost"
              onClick={() =>
                onShareItem?.({
                  content_type: "profile",
                  content_id: profile.user_id || String(profile.member_id),
                  user_id: profile.user_id,
                  title: `${profile.full_name} — ${profile.department} (${profile.role})`,
                  subtitle: profile.bio || "Researcher on Research Commons for XYZ University",
                })
              }
            >
              ↗ Share Profile
            </button>
          </div>
        </div>

        {/* Metrics & Shared Interests */}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 16, marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--border)" }}>
          <span><strong>{profile.friends_count || 0}</strong> Friends</span>
          <span><strong>{profile.followers_count || 0}</strong> Followers</span>
          <span><strong>{profile.following_count || 0}</strong> Following</span>
          {!profile.is_self && (
            <span><strong>{profile.mutual_friends_count || 0}</strong> Mutual Friends</span>
          )}
          <span><strong>{profile.posts_count || 0}</strong> Public Posts</span>
          <span><strong>{(profile.publications || []).length + (profile.published_research || []).length}</strong> Publications</span>
        </div>

        {(profile.shared_interests || []).length > 0 && !profile.is_self && (
          <div style={{ marginTop: 10 }}>
            <span className="why-pill">
              Shared interests with you: {profile.shared_interests.join(" · ")}
            </span>
          </div>
        )}

        <div className="tag-row" style={{ marginTop: 12, marginBottom: 0 }}>
          {(profile.interests || []).map((t, i) => (
            <span key={`int-${i}`} className="tag-pill">{t}</span>
          ))}
          {(profile.skills || []).map((s, i) => (
            <span key={`sk-${i}`} className="tag-pill" style={{ borderColor: "var(--gold)" }}>⚡ {s}</span>
          ))}
          {(profile.topics || []).map((tp, i) => (
            <span key={`tp-${i}`} className="tag-pill">#{tp}</span>
          ))}
        </div>
      </div>

      {/* Sub Tabs */}
      <div className="tabs-row">
        {[
          { id: "publications", label: `Publications (${(profile.publications || []).length + (profile.published_research || []).length})` },
          { id: "posts", label: `Public Posts (${(profile.recent_posts || []).length})` },
          { id: "friends", label: `Friends & Mutuals (${profile.friends_count || 0})` },
          { id: "network", label: `Followers & Following` },
        ].map((t) => (
          <button
            key={t.id}
            type="button"
            className={`tab-chip ${subTab === t.id ? "active" : ""}`}
            onClick={() => setSubTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {subTab === "publications" && (
        <div style={{ display: "grid", gap: 14 }}>
          {profile.is_self && (
            <form className="card" onSubmit={handleAddPublication}>
              <h3 style={{ marginTop: 0 }}>Add Publication / Preprint Link</h3>
              <div className="form-grid-2">
                <div>
                  <label className="field-label">Paper Title</label>
                  <input className="input" required value={pubTitle} onChange={(e) => setPubTitle(e.target.value)} placeholder="e.g., Hybrid Vector Search in Academic Commons" />
                </div>
                <div>
                  <label className="field-label">Authors (comma separated)</label>
                  <input className="input" value={pubAuthors} onChange={(e) => setPubAuthors(e.target.value)} placeholder="Gagan T, Kavya Menon" />
                </div>
                <div>
                  <label className="field-label">Venue / Journal</label>
                  <input className="input" value={pubVenue} onChange={(e) => setPubVenue(e.target.value)} placeholder="IEEE / NeurIPS / arXiv" />
                </div>
                <div>
                  <label className="field-label">Year &amp; DOI</label>
                  <div style={{ display: "flex", gap: 8 }}>
                    <input className="input" type="number" min={1950} max={2100} style={{ width: 100 }} placeholder="2026" value={pubYear} onChange={(e) => setPubYear(e.target.value)} />
                    <input className="input" placeholder="10.xxxx/..." value={pubDoi} onChange={(e) => setPubDoi(e.target.value)} />
                  </div>
                </div>
              </div>
              <label className="field-label">Paper / PDF URL</label>
              <input className="input" type="url" placeholder="https://arxiv.org/abs/..." value={pubUrl} onChange={(e) => setPubUrl(e.target.value)} />
              <button type="submit" className="btn-primary" style={{ marginTop: 12 }} disabled={addingPub}>
                {addingPub ? "Adding..." : "+ Add Publication Link"}
              </button>
            </form>
          )}

          {(profile.publications || []).map((pub) => (
            <div key={`pub-${pub.id}`} className="card">
              <div style={{ display: "flex", justifyContent: "space-between", gap: 10, alignItems: "flex-start" }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 15 }}>{pub.title}</div>
                  <div className="page-sub" style={{ fontSize: 12.5, marginTop: 3 }}>
                    {(pub.authors || []).join(", ") || profile.full_name}
                    {pub.venue ? ` · ${pub.venue}` : ""}
                    {pub.published_year ? ` · ${pub.published_year}` : ""}
                    {pub.doi ? ` · DOI: ${pub.doi}` : ""}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  {pub.url && (
                    <a href={pub.url} target="_blank" rel="noopener noreferrer" className="btn-secondary" style={{ fontSize: 12, padding: "5px 10px" }}>
                      Open ↗
                    </a>
                  )}
                  {profile.is_self && (
                    <button type="button" className="btn-ghost" style={{ fontSize: 12, color: "var(--danger)" }} onClick={() => handleDeletePublication(pub.id)}>
                      Remove
                    </button>
                  )}
                </div>
              </div>
            </div>
          ))}

          {(profile.published_research || []).length > 0 && (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Published / Indexed Library Papers</h3>
              <div style={{ display: "grid", gap: 8 }}>
                {profile.published_research.map((pr) => (
                  <div key={pr.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 10px", background: "var(--surface-2)", borderRadius: 10 }}>
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 13.5 }}>{pr.title}</div>
                      <div className="page-sub" style={{ fontSize: 12 }}>{pr.source} · {pr.published_year || "n/a"}</div>
                    </div>
                    <button type="button" className="btn-secondary" style={{ fontSize: 12, padding: "5px 10px" }} onClick={() => onOpenPaper?.(pr.id)}>
                      Open PDF ↗
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {(profile.publications || []).length === 0 && (profile.published_research || []).length === 0 && (
            <div className="card"><p className="page-sub">No listed publications yet.</p></div>
          )}
        </div>
      )}

      {subTab === "posts" && (
        <div style={{ display: "grid", gap: 12 }}>
          {(profile.recent_posts || []).map((p) => (
            <div key={p.id} className="card">
              <div className="page-sub" style={{ fontSize: 12 }}>
                {p.department} · {formatRelativeDate(p.created_at)} · ▲ {p.upvotes}
              </div>
              <button type="button" className="post-title" style={{ margin: "4px 0" }} onClick={() => onOpenPost?.(p.id)}>
                {p.title}
              </button>
              <p className="page-sub" style={{ margin: "4px 0 8px" }}>
                {p.body?.slice(0, 220)}{p.body?.length > 220 ? "..." : ""}
              </p>
              <div style={{ display: "flex", gap: 8 }}>
                {p.paper_id && (
                  <button type="button" className="btn-secondary" style={{ fontSize: 12 }} onClick={() => onOpenPaper?.(p.paper_id)}>
                    📄 {p.paper_title}
                  </button>
                )}
                <button
                  type="button"
                  className="btn-ghost"
                  style={{ fontSize: 12 }}
                  onClick={() => onShareItem?.({ content_type: "post", content_id: String(p.id), post_id: p.id, title: p.title, subtitle: `${profile.full_name} · ${p.department}` })}
                >
                  ↗ Share
                </button>
              </div>
            </div>
          ))}
          {(profile.recent_posts || []).length === 0 && (
            <div className="card"><p className="page-sub">No public research posts yet.</p></div>
          )}
        </div>
      )}

      {subTab === "friends" && (
        <div style={{ display: "grid", gap: 16 }}>
          {!profile.is_self && (profile.mutual_friends || []).length > 0 && (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Mutual Friends ({profile.mutual_friends.length})</h3>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {profile.mutual_friends.map((mf) => (
                  <button key={mf.user_id} type="button" className="tag-pill" style={{ cursor: "pointer" }} onClick={() => onOpenProfile?.(mf.user_id)}>
                    {mf.full_name} ({mf.department})
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="card">
            <h3 style={{ marginTop: 0 }}>Friends ({profile.friends_count || 0})</h3>
            {!profile.is_self && profile.privacy_settings?.show_friends === false ? (
              <p className="page-sub">Friends list is private per this researcher's privacy settings.</p>
            ) : (profile.friends || []).length === 0 ? (
              <p className="page-sub">No friends added yet.</p>
            ) : (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 10 }}>
                {profile.friends.map((fr) => (
                  <div key={fr.user_id} className="card" style={{ background: "var(--surface-2)", padding: 12 }}>
                    <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(fr.user_id)}>
                      {fr.full_name}
                    </button>
                    <div className="page-sub" style={{ fontSize: 12 }}>{fr.department} · {fr.role}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === "network" && (
        <div className="form-grid-2">
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Followers ({profile.followers_count || 0})</h3>
            {(profile.followers || []).length === 0 ? (
              <p className="page-sub">{profile.privacy_settings?.show_followers === false ? "Hidden by privacy settings." : "No followers yet."}</p>
            ) : (
              profile.followers.map((f, idx) => (
                <div key={f.user_id || f.member_id || idx} style={{ padding: "7px 0", borderBottom: "1px solid var(--border)" }}>
                  <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(f.user_id || String(f.member_id))}>
                    {f.full_name}
                  </button>
                  <div className="page-sub" style={{ fontSize: 12 }}>{f.department} · {f.role}</div>
                </div>
              ))
            )}
          </div>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Following ({profile.following_count || 0})</h3>
            {(profile.following || []).length === 0 ? (
              <p className="page-sub">{profile.privacy_settings?.show_followers === false ? "Hidden by privacy settings." : "Not following anyone yet."}</p>
            ) : (
              profile.following.map((f, idx) => (
                <div key={f.user_id || f.member_id || idx} style={{ padding: "7px 0", borderBottom: "1px solid var(--border)" }}>
                  <button type="button" className="post-author-btn" onClick={() => onOpenProfile?.(f.user_id || String(f.member_id))}>
                    {f.full_name}
                  </button>
                  <div className="page-sub" style={{ fontSize: 12 }}>{f.department} · {f.role}</div>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
