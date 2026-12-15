import React, { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "../api";

const DEPTS = ["CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO"];

export function SettingsView({ user, onUserUpdated, onOpenMyProfile, notify }) {
  const [fullName, setFullName] = useState(user?.full_name || "");
  const [univId, setUnivId] = useState(user?.university_id || "");
  const [dept, setDept] = useState(user?.department || "CSE");
  const [role, setRole] = useState(user?.role || "student");
  const [batchYear, setBatchYear] = useState(user?.batch_year ? String(user.batch_year) : "");
  const [bio, setBio] = useState(user?.bio || "");
  const [homepageUrl, setHomepageUrl] = useState(user?.homepage_url || "");
  const [publicationsUrl, setPublicationsUrl] = useState(user?.publications_url || "");
  const [skillsText, setSkillsText] = useState((user?.skills || []).join(", "));
  const [topicsText, setTopicsText] = useState((user?.topics || []).join(", "));
  const [newPwd, setNewPwd] = useState("");
  const [avatarUploading, setAvatarUploading] = useState(false);

  const [privacy, setPrivacy] = useState({
    show_email: false,
    show_friends: true,
    show_followers: true,
    show_saved_papers: true,
    allow_friend_requests: true,
    allow_messages_from: "everyone",
    ...(user?.privacy_settings || {}),
  });

  const [profStatus, setProfStatus] = useState(null);
  const [savingProfile, setSavingProfile] = useState(false);

  const [allInterests, setAllInterests] = useState([]);
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [intStatus, setIntStatus] = useState(null);
  const [savingInterests, setSavingInterests] = useState(false);

  const [followedTopics, setFollowedTopics] = useState([]);
  const [newTopic, setNewTopic] = useState("");
  const [topicBusy, setTopicBusy] = useState(false);

  useEffect(() => {
    setFullName(user?.full_name || "");
    setUnivId(user?.university_id || "");
    setDept(user?.department || "CSE");
    setRole(user?.role || "student");
    setBatchYear(user?.batch_year ? String(user.batch_year) : "");
    setBio(user?.bio || "");
    setHomepageUrl(user?.homepage_url || "");
    setPublicationsUrl(user?.publications_url || "");
    setSkillsText((user?.skills || []).join(", "));
    setTopicsText((user?.topics || []).join(", "));
    setPrivacy({
      show_email: false,
      show_friends: true,
      show_followers: true,
      show_saved_papers: true,
      allow_friend_requests: true,
      allow_messages_from: "everyone",
      ...(user?.privacy_settings || {}),
    });

    if (String(user?.role || "").toLowerCase() === "admin") {
      return;
    }
    Promise.all([
      apiGet("/interests"),
      apiGet("/users/me/interests"),
      apiGet("/users/me/topics").catch(() => []),
    ])
      .then(([allList, myData, topicRows]) => {
        setAllInterests(Array.isArray(allList) ? allList : []);
        const ids = new Set((myData?.interests || []).map((x) => x.id));
        setSelectedIds(ids);
        setFollowedTopics(Array.isArray(topicRows) ? topicRows : []);
      })
      .catch(() => {});
  }, [user?.user_id, user?.role, user?.onboarding_completed, user?.updated_at]);

  const deptOptions = user?.department && !DEPTS.includes(user.department)
    ? [...DEPTS, user.department]
    : DEPTS;
  const isAdmin = String(user?.role || "").toLowerCase() === "admin";

  const handleAvatarUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file || avatarUploading) return;
    setAvatarUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const updated = await apiPost("/users/me/avatar", fd);
      onUserUpdated?.({ ...user, ...updated });
      notify?.("Profile picture updated!");
    } catch (err) {
      notify?.(err.message);
    } finally {
      setAvatarUploading(false);
    }
  };

  const handleSaveProfile = async (e) => {
    e.preventDefault();
    if (savingProfile) return;
    setProfStatus(null);
    setSavingProfile(true);
    try {
      const skillsList = skillsText.split(",").map((s) => s.trim()).filter(Boolean);
      const topicsList = topicsText.split(",").map((s) => s.trim()).filter(Boolean);
      const interestsList = allInterests.filter((i) => selectedIds.has(i.id)).map((i) => i.name);

      const updated = await apiPut("/users/me/profile", isAdmin ? {
        full_name: fullName.trim(),
        university_id: univId.trim() || null,
        department: dept,
        role: user?.role || "admin",
        batch_year: user?.batch_year ?? null,
        bio: user?.bio ?? null,
        homepage_url: user?.homepage_url ?? null,
        publications_url: user?.publications_url ?? null,
        interests: Array.isArray(user?.interests) ? user.interests : [],
        skills: Array.isArray(user?.skills) ? user.skills : [],
        topics: Array.isArray(user?.topics) ? user.topics : [],
        privacy_settings: user?.privacy_settings || privacy,
        new_password: newPwd || null,
      } : {
        full_name: fullName.trim(),
        university_id: univId.trim() || null,
        department: dept,
        role: user?.role || "student",
        batch_year: batchYear.trim() ? Number(batchYear.trim()) : null,
        bio: bio.trim() || null,
        homepage_url: homepageUrl.trim() || null,
        publications_url: publicationsUrl.trim() || null,
        interests: interestsList,
        skills: skillsList,
        topics: topicsList,
        privacy_settings: privacy,
        new_password: newPwd || null,
      });
      onUserUpdated?.({ ...user, ...updated });
      setNewPwd("");
      setProfStatus({ type: "ok", msg: "Profile, skills, and privacy settings updated cleanly." });
      notify?.("Profile settings saved.");
    } catch (err) {
      setProfStatus({ type: "error", msg: err.message });
      notify?.(err.message);
    } finally {
      setSavingProfile(false);
    }
  };

  const handleFollowTopic = async (e) => {
    e.preventDefault();
    if (!newTopic.trim() || topicBusy) return;
    setTopicBusy(true);
    try {
      const res = await apiPost("/users/me/topics/follow", { topic: newTopic.trim() });
      setFollowedTopics(Array.isArray(res?.followed_topics) ? res.followed_topics : []);
      setNewTopic("");
      notify?.(`Following topic: ${res.topic}`);
    } catch (err) {
      notify?.(err.message);
    } finally {
      setTopicBusy(false);
    }
  };

  const handleUnfollowTopic = async (topic) => {
    try {
      const res = await apiDelete(`/users/me/topics/follow?topic=${encodeURIComponent(topic)}`);
      setFollowedTopics(Array.isArray(res?.followed_topics) ? res.followed_topics : []);
      notify?.(`Unfollowed topic: ${topic}`);
    } catch (err) {
      notify?.(err.message);
    }
  };

  const handleSaveInterests = async () => {
    if (savingInterests) return;
    if (selectedIds.size === 0) {
      setIntStatus({ type: "error", msg: "Please select at least one research interest." });
      return;
    }
    setIntStatus(null);
    setSavingInterests(true);
    try {
      const res = await apiPut("/users/me/interests", {
        interest_ids: Array.from(selectedIds),
      });
      const names = (res?.interests || []).map((x) => x.name);
      onUserUpdated?.({ ...user, interests: names, onboarding_completed: true });
      setIntStatus({
        type: "ok",
        msg: "Research interests updated — your For You feed now reflects these topics.",
      });
      notify?.("Research interests saved!");
    } catch (err) {
      setIntStatus({ type: "error", msg: err.message });
      notify?.(err.message);
    } finally {
      setSavingInterests(false);
    }
  };

  const initials = String(user?.full_name || "CU")
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || "")
    .join("") || "CU";

  return (
    <div className="page-container">
      <div className="page-header">
        <div>
          <h1>{isAdmin ? "Admin Account Settings" : "Settings & Researcher Profile"}</h1>
          <p className="page-sub">
            {isAdmin
              ? "Manage your administrator name, department, university ID, avatar, and password."
              : "Manage your avatar, bio, skills, publication links, privacy controls, and research interests."}
          </p>
        </div>
        {onOpenMyProfile && (
          <button type="button" className="btn-secondary" onClick={() => onOpenMyProfile()}>
            View My Public Profile →
          </button>
        )}
      </div>

      <div style={{ display: "grid", gap: 20 }}>
        <div className="card">
          <div style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap", marginBottom: 16, paddingBottom: 14, borderBottom: "1px solid var(--border)" }}>
            {user?.avatar_url ? (
              <img src={user.avatar_url} alt={user.full_name} className="profile-avatar-lg" />
            ) : (
              <div className="profile-avatar-lg profile-avatar-fallback">{initials}</div>
            )}
            <div>
              <h3 style={{ margin: "0 0 4px" }}>{user?.full_name}</h3>
              <div className="page-sub" style={{ fontSize: 12.5, marginBottom: 8 }}>
                {user?.email} · Role: <strong>{user?.role || "student"}</strong>
              </div>
              <label className="btn-secondary" style={{ fontSize: 12.5, cursor: "pointer", display: "inline-block" }}>
                {avatarUploading ? "Uploading..." : "📷 Upload Profile Picture"}
                <input
                  type="file"
                  accept=".png,.jpg,.jpeg,.webp"
                  style={{ display: "none" }}
                  onChange={handleAvatarUpload}
                  disabled={avatarUploading}
                />
              </label>
            </div>
          </div>

          <form onSubmit={handleSaveProfile}>
            <div className="form-grid-2">
              <div>
                <label className="field-label">Full Name</label>
                <input className="input" minLength={2} maxLength={120} value={fullName} onChange={(e) => setFullName(e.target.value)} required />
              </div>
              <div>
                <label className="field-label">University ID</label>
                <input className="input" maxLength={64} value={univId} onChange={(e) => setUnivId(e.target.value)} />
              </div>
              <div>
                <label className="field-label">Department</label>
                <select className="select" value={dept} onChange={(e) => setDept(e.target.value)}>
                  {deptOptions.map((d) => (
                    <option key={d} value={d}>{d}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="field-label">
                  Institutional Role {isAdmin ? "(manage roles in Registered Accounts)" : "(verified account role)"}
                </label>
                <select className="select" value={role} disabled onChange={(e) => setRole(e.target.value)}>
                  <option value="student">Student</option>
                  <option value="researcher">Researcher</option>
                  <option value="faculty">Faculty</option>
                  <option value="admin">Admin</option>
                </select>
              </div>
              {!isAdmin && (
                <div>
                  <label className="field-label">Batch Year</label>
                  <input className="input" type="number" min={1990} max={2040} value={batchYear} onChange={(e) => setBatchYear(e.target.value)} />
                </div>
              )}
              <div>
                <label className="field-label">New Password (optional)</label>
                <input className="input" type="password" minLength={6} maxLength={128} placeholder="Leave blank to keep current password" value={newPwd} onChange={(e) => setNewPwd(e.target.value)} />
              </div>
              {!isAdmin && (
                <>
                  <div>
                    <label className="field-label">Personal Website URL</label>
                    <input className="input" type="url" maxLength={300} placeholder="https://xyzuniversity.edu.in/~researcher" value={homepageUrl} onChange={(e) => setHomepageUrl(e.target.value)} />
                  </div>
                  <div>
                    <label className="field-label">Google Scholar / Publications URL</label>
                    <input className="input" type="url" maxLength={300} placeholder="https://scholar.google.com/citations?user=..." value={publicationsUrl} onChange={(e) => setPublicationsUrl(e.target.value)} />
                  </div>
                  <div>
                    <label className="field-label">Skills &amp; Expertise (comma separated)</label>
                    <input className="input" value={skillsText} onChange={(e) => setSkillsText(e.target.value)} placeholder="Python, PyTorch, PostgreSQL, pgvector, Robotics" />
                  </div>
                  <div>
                    <label className="field-label">Research Topics (comma separated)</label>
                    <input className="input" value={topicsText} onChange={(e) => setTopicsText(e.target.value)} placeholder="RAG, Diffusion Models, Federated Learning" />
                  </div>
                </>
              )}
            </div>

            {!isAdmin && (
              <>
                <label className="field-label">Academic Biography</label>
                <textarea rows={2} className="textarea" maxLength={1000} value={bio} onChange={(e) => setBio(e.target.value)} />

                <div style={{ marginTop: 14, padding: 14, borderRadius: 12, background: "var(--surface-2)", border: "1px solid var(--border)" }}>
                  <h4 style={{ margin: "0 0 10px" }}>Privacy Controls</h4>
                  <div className="form-grid-2">
                    <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13 }}>
                      <input type="checkbox" checked={Boolean(privacy.show_email)} onChange={(e) => setPrivacy((p) => ({ ...p, show_email: e.target.checked }))} />
                      <span>Show institutional email on public profile</span>
                    </label>
                    <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13 }}>
                      <input type="checkbox" checked={Boolean(privacy.show_friends)} onChange={(e) => setPrivacy((p) => ({ ...p, show_friends: e.target.checked }))} />
                      <span>Allow researchers to view my friends list</span>
                    </label>
                    <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13 }}>
                      <input type="checkbox" checked={Boolean(privacy.show_followers)} onChange={(e) => setPrivacy((p) => ({ ...p, show_followers: e.target.checked }))} />
                      <span>Show followers &amp; following lists</span>
                    </label>
                    <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13 }}>
                      <input type="checkbox" checked={Boolean(privacy.allow_friend_requests)} onChange={(e) => setPrivacy((p) => ({ ...p, allow_friend_requests: e.target.checked }))} />
                      <span>Allow incoming friend requests</span>
                    </label>
                  </div>
                  <div style={{ marginTop: 10 }}>
                    <label className="field-label" style={{ marginTop: 0 }}>Who can send you direct messages?</label>
                    <select className="select" style={{ maxWidth: 260 }} value={privacy.allow_messages_from || "everyone"} onChange={(e) => setPrivacy((p) => ({ ...p, allow_messages_from: e.target.value }))}>
                      <option value="everyone">Anyone at XYZ University</option>
                      <option value="friends_only">Friends Only</option>
                      <option value="nobody">Nobody</option>
                    </select>
                  </div>
                </div>
              </>
            )}

            {profStatus && (
              <div className={`alert ${profStatus.type === "error" ? "alert-error" : "alert-ok"}`}>
                {profStatus.msg}
              </div>
            )}
            <button type="submit" className="btn-primary" style={{ marginTop: 12 }} disabled={savingProfile}>
              {savingProfile ? "Saving..." : isAdmin ? "Save Admin Settings" : "Save Profile & Privacy"}
            </button>
          </form>
        </div>

        {!isAdmin && (
          <>
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <h3 style={{ margin: 0 }}>Research Interests</h3>
                <span className="tag-pill">{selectedIds.size} selected</span>
              </div>
              <div className="interests-grid">
                {allInterests.map((item) => {
                  const active = selectedIds.has(item.id);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`interest-card ${active ? "selected" : ""}`}
                      onClick={() =>
                        setSelectedIds((prev) => {
                          const next = new Set(prev);
                          if (next.has(item.id)) next.delete(item.id);
                          else next.add(item.id);
                          return next;
                        })
                      }
                    >
                      <div className="interest-card-title">
                        <span>{item.name}</span>
                        <span>{active ? "✓" : "+"}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
              {intStatus && (
                <div className={`alert ${intStatus.type === "error" ? "alert-error" : "alert-ok"}`}>
                  {intStatus.msg}
                </div>
              )}
              <button type="button" className="btn-primary" style={{ marginTop: 6 }} disabled={savingInterests} onClick={handleSaveInterests}>
                {savingInterests ? "Saving..." : "Save Research Interests"}
              </button>
            </div>

            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <div>
                  <h3 style={{ margin: 0 }}>Followed Research Topics</h3>
                  <p className="page-sub" style={{ marginTop: 4 }}>
                    Follow custom keywords or topics to receive updates in your Following &amp; For You feeds.
                  </p>
                </div>
                <span className="tag-pill">{followedTopics.length} followed</span>
              </div>

              <form onSubmit={handleFollowTopic} style={{ display: "flex", gap: 8, marginTop: 12 }}>
                <input className="input" placeholder="e.g., retrieval-augmented generation, minhash, federated learning" value={newTopic} onChange={(e) => setNewTopic(e.target.value)} minLength={2} maxLength={80} />
                <button type="submit" className="btn-primary" disabled={topicBusy || newTopic.trim().length < 2}>
                  {topicBusy ? "Adding..." : "+ Follow Topic"}
                </button>
              </form>

              <div className="tag-row" style={{ marginTop: 12, marginBottom: 0 }}>
                {followedTopics.length === 0 ? (
                  <span className="page-sub">No topics followed yet. Add a topic above or click a #tag on any post.</span>
                ) : (
                  followedTopics.map((t) => (
                    <button key={t.topic} type="button" className="tag-pill" style={{ cursor: "pointer" }} onClick={() => handleUnfollowTopic(t.topic)} title="Click to unfollow topic">
                      ✓ #{t.topic} ✕
                    </button>
                  ))
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
