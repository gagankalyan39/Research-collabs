import React, { useEffect, useMemo, useState } from "react";
import { apiGet, apiPost, formatRelativeDate } from "../../api";

export function MemberAndModerationPage({
  user,
  allUsers = [],
  auditLogs = [],
  filters,
  onReload,
  notify,
}) {
  const [search, setSearch] = useState("");
  const [roleFilter, setRoleFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all"); // all | active | blocked | reported
  const [busyUid, setBusyUid] = useState("");
  const [blockTarget, setBlockTarget] = useState(null);
  const [blockReason, setBlockReason] = useState("");
  const [roleConfirm, setRoleConfirm] = useState(null); // { user, newRole }
  const [profileDrawer, setProfileDrawer] = useState(null);
  const [profileLoading, setProfileLoading] = useState(false);
  const [auditList, setAuditList] = useState(auditLogs);

  useEffect(() => {
    setAuditList(auditLogs);
  }, [auditLogs]);

  const refreshAuditLogs = () => {
    apiGet("/admin/audit-logs?limit=50")
      .then((res) => setAuditList(res?.items || []))
      .catch(() => {});
  };

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return allUsers.filter((u) => {
      if (filters.department && String(u.department || "").toUpperCase() !== filters.department) return false;
      if (roleFilter !== "all" && u.role !== roleFilter) return false;
      if (statusFilter === "active" && u.is_blocked) return false;
      if (statusFilter === "blocked" && !u.is_blocked) return false;
      if (statusFilter === "reported" && Number(u.reports_count || 0) === 0) return false;
      if (!q) return true;
      return `${u.full_name} ${u.email} ${u.department} ${u.university_id} ${u.role}`.toLowerCase().includes(q);
    });
  }, [allUsers, search, roleFilter, statusFilter, filters.department]);

  const openMemberProfile = async (uid) => {
    setProfileLoading(true);
    try {
      const res = await apiGet(`/admin/users/${uid}/profile`);
      setProfileDrawer(res);
    } catch (e) {
      notify?.(e.message);
    } finally {
      setProfileLoading(false);
    }
  };

  const confirmRoleUpdate = async () => {
    if (!roleConfirm) return;
    const { target, newRole } = roleConfirm;
    setBusyUid(target.user_id);
    try {
      await apiPost(`/admin/users/${target.user_id}/role`, { role: newRole });
      setRoleConfirm(null);
      notify?.(`Updated ${target.full_name} role to ${newRole}.`);
      refreshAuditLogs();
      await onReload?.();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setBusyUid("");
    }
  };

  const confirmBlock = async (e) => {
    e.preventDefault();
    if (!blockTarget) return;
    setBusyUid(blockTarget.user_id);
    try {
      const res = await apiPost(`/admin/users/${blockTarget.user_id}/block`, {
        blocked: true,
        reason: blockReason.trim() || null,
      });
      setBlockTarget(null);
      setBlockReason("");
      notify?.(`Suspended ${blockTarget.full_name} (${res.revoked_sessions || 0} sessions revoked).`);
      refreshAuditLogs();
      await onReload?.();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setBusyUid("");
    }
  };

  const handleUnblock = async (target) => {
    setBusyUid(target.user_id);
    try {
      await apiPost(`/admin/users/${target.user_id}/block`, { blocked: false });
      notify?.(`Reactivated ${target.full_name}.`);
      refreshAuditLogs();
      await onReload?.();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setBusyUid("");
    }
  };

  const handleRevokeSessions = async (target) => {
    setBusyUid(target.user_id);
    try {
      const res = await apiPost(`/admin/users/${target.user_id}/revoke-sessions`, {});
      notify?.(`Ended ${res.revoked_sessions || 0} active session(s) for ${target.full_name}.`);
      refreshAuditLogs();
      await onReload?.();
    } catch (err) {
      notify?.(err.message);
    } finally {
      setBusyUid("");
    }
  };

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Member Management ({filtered.length} shown of {allUsers.length})</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Inspect public profiles, review reported accounts, assign institutional roles, or suspend/reactivate accounts (all actions audited).
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input
              className="input"
              style={{ width: 240 }}
              placeholder="Search name, email, dept, ID..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select className="select" style={{ width: 145 }} value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)}>
              <option value="all">All Roles</option>
              <option value="student">Student</option>
              <option value="researcher">Researcher</option>
              <option value="faculty">Faculty</option>
              <option value="admin">Admin</option>
            </select>
          </div>
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 14 }}>
          {[
            { id: "all", label: `All (${allUsers.length})` },
            { id: "active", label: `Active (${allUsers.filter((u) => !u.is_blocked).length})` },
            { id: "blocked", label: `Suspended (${allUsers.filter((u) => u.is_blocked).length})` },
            { id: "reported", label: `Reported (${allUsers.filter((u) => Number(u.reports_count || 0) > 0).length})` },
          ].map((s) => (
            <button
              key={s.id}
              type="button"
              className={`tab-chip ${statusFilter === s.id ? "active" : ""}`}
              style={{ padding: "5px 12px", fontSize: 12 }}
              onClick={() => setStatusFilter(s.id)}
            >
              {s.label}
            </button>
          ))}
        </div>

        <div style={{ overflowX: "auto" }}>
          <table className="admin-table">
            <thead>
              <tr>
                <th>Member</th>
                <th>Dept</th>
                <th>Registered</th>
                <th>Status</th>
                <th>Activity Summary</th>
                <th>Role</th>
                <th style={{ textAlign: "right" }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr><td colSpan={7} className="page-sub" style={{ textAlign: "center", padding: 20 }}>No members match current filters.</td></tr>
              ) : filtered.map((u) => {
                const isSelf = u.user_id === user?.user_id;
                const busy = busyUid === u.user_id;
                return (
                  <tr key={u.user_id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>
                        {u.full_name} {isSelf && <span className="page-sub" style={{ fontSize: 11 }}>(You)</span>}
                      </div>
                      <div className="page-sub" style={{ fontFamily: "var(--font-mono)", fontSize: 11.5 }}>
                        {u.email}{u.university_id ? ` · ${u.university_id}` : ""}
                      </div>
                    </td>
                    <td><span className="tag-pill">{u.department || "—"}</span></td>
                    <td className="page-sub" style={{ fontSize: 12 }}>{u.created_at ? String(u.created_at).slice(0, 10) : "—"}</td>
                    <td>
                      {u.is_blocked ? (
                        <div>
                          <span className="admin-status-pill blocked">Suspended</span>
                          {u.blocked_reason && <div className="page-sub" style={{ fontSize: 11 }}>{u.blocked_reason}</div>}
                        </div>
                      ) : (
                        <span className="admin-status-pill active">Active</span>
                      )}
                      {Number(u.reports_count || 0) > 0 && (
                        <div className="admin-status-pill blocked" style={{ marginTop: 4 }}>{u.reports_count} report(s)</div>
                      )}
                    </td>
                    <td className="page-sub" style={{ fontSize: 12 }}>
                      {u.active_sessions > 0 ? <strong style={{ color: "var(--teal)" }}>{u.active_sessions} online · </strong> : "Offline · "}
                      {u.posts_count || 0} posts · {u.activity_count || 0} actions
                    </td>
                    <td>
                      <select
                        className="select"
                        style={{ width: 122, padding: "4px 8px", fontSize: 12 }}
                        value={u.role}
                        disabled={busy}
                        onChange={(e) => {
                          if (e.target.value !== u.role) setRoleConfirm({ target: u, newRole: e.target.value });
                        }}
                      >
                        <option value="student">student</option>
                        <option value="researcher">researcher</option>
                        <option value="faculty">faculty</option>
                        <option value="admin">admin</option>
                      </select>
                    </td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                      <div style={{ display: "inline-flex", gap: 6 }}>
                        <button type="button" className="btn-secondary" style={{ padding: "4px 9px", fontSize: 12 }} onClick={() => openMemberProfile(u.user_id)}>
                          Inspect
                        </button>
                        {!isSelf && (
                          u.is_blocked ? (
                            <button type="button" className="btn-secondary" style={{ padding: "4px 9px", fontSize: 12 }} disabled={busy} onClick={() => handleUnblock(u)}>
                              Reactivate
                            </button>
                          ) : (
                            <>
                              {u.active_sessions > 0 && (
                                <button type="button" className="btn-ghost" style={{ fontSize: 12 }} disabled={busy} onClick={() => handleRevokeSessions(u)}>
                                  Kick
                                </button>
                              )}
                              <button type="button" className="btn-danger" style={{ padding: "4px 9px", fontSize: 12 }} disabled={busy} onClick={() => { setBlockTarget(u); setBlockReason(""); }}>
                                Suspend
                              </button>
                            </>
                          )
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Administrative Audit Log */}
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Administrative Audit Log ({auditList.length})</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              Immutable server-side record of role updates, suspensions, session revocations, alert dispositions, and pipeline/eval triggers.
            </p>
          </div>
          <button type="button" className="btn-ghost" onClick={refreshAuditLogs}>⟳ Reload Log</button>
        </div>
        <div style={{ overflowX: "auto", maxHeight: 340, overflowY: "auto" }}>
          <table className="admin-table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Administrator</th>
                <th>Action</th>
                <th>Target</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {auditList.length === 0 ? (
                <tr><td colSpan={5} className="page-sub">No audit log events recorded yet.</td></tr>
              ) : auditList.map((a) => (
                <tr key={a.id}>
                  <td className="page-sub" style={{ fontSize: 11.8, whiteSpace: "nowrap" }}>{formatRelativeDate(a.created_at)}</td>
                  <td style={{ fontSize: 12.5 }}>{a.admin_email}</td>
                  <td><span className="admin-status-pill neutral">{a.action_type}</span></td>
                  <td className="page-sub" style={{ fontSize: 12 }}>{a.target_type}{a.target_id ? ` · ${a.target_id}` : ""}</td>
                  <td className="page-sub" style={{ fontSize: 11.8 }}>
                    {a.details?.email || a.details?.status || a.details?.to_role || (a.details?.reason ? `Reason: ${a.details.reason}` : "Recorded")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Role Change Confirmation Modal */}
      {roleConfirm && (
        <div className="admin-modal-backdrop" role="dialog" aria-modal="true">
          <div className="admin-modal-card">
            <h3 style={{ margin: "0 0 8px" }}>Confirm Role Update</h3>
            <p className="page-sub" style={{ fontSize: 13 }}>
              Change <strong>{roleConfirm.target.full_name}</strong> ({roleConfirm.target.email}) from{" "}
              <strong>{roleConfirm.target.role}</strong> to <strong>{roleConfirm.newRole}</strong>? This change will be recorded in the admin audit log.
            </p>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
              <button type="button" className="btn-ghost" onClick={() => setRoleConfirm(null)}>Cancel</button>
              <button type="button" className="btn-primary" disabled={busyUid === roleConfirm.target.user_id} onClick={confirmRoleUpdate}>
                Confirm Change
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Suspend Account Confirmation Modal */}
      {blockTarget && (
        <div className="admin-modal-backdrop" role="dialog" aria-modal="true">
          <form className="admin-modal-card" onSubmit={confirmBlock}>
            <h3 style={{ margin: "0 0 8px" }}>Suspend {blockTarget.full_name}?</h3>
            <p className="page-sub" style={{ fontSize: 12.8 }}>
              Suspending <strong>{blockTarget.email}</strong> immediately terminates active sessions and blocks future sign-ins until reactivated.
            </p>
            <label className="field-label">Moderation Reason (logged in audit trail)</label>
            <input
              className="input"
              maxLength={280}
              placeholder="e.g., Confirmed spam burst / policy review"
              value={blockReason}
              onChange={(e) => setBlockReason(e.target.value)}
              autoFocus
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
              <button type="button" className="btn-ghost" onClick={() => setBlockTarget(null)}>Cancel</button>
              <button type="submit" className="btn-danger" disabled={busyUid === blockTarget.user_id}>Confirm Suspend</button>
            </div>
          </form>
        </div>
      )}

      {/* Permitted Profile Inspector Modal */}
      {(profileDrawer || profileLoading) && (
        <div className="admin-modal-backdrop" role="dialog" aria-modal="true">
          <div className="admin-modal-card" style={{ width: "min(600px, 100%)", maxHeight: "88vh", overflowY: "auto" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0 }}>Permitted Profile Inspector</h3>
              <button type="button" className="btn-ghost" onClick={() => setProfileDrawer(null)}>✕</button>
            </div>
            {profileLoading ? (
              <p className="page-sub">Loading member details...</p>
            ) : profileDrawer?.profile && (
              <div style={{ marginTop: 12, display: "grid", gap: 12 }}>
                <div>
                  <strong style={{ fontSize: 16 }}>{profileDrawer.profile.full_name}</strong>
                  <div className="page-sub" style={{ fontSize: 12.5 }}>
                    {profileDrawer.profile.email} · {profileDrawer.profile.department || "—"} · {profileDrawer.profile.role} · Joined {String(profileDrawer.profile.created_at || "").slice(0, 10)}
                  </div>
                  {profileDrawer.profile.bio && <p className="page-sub" style={{ marginTop: 6 }}>{profileDrawer.profile.bio}</p>}
                </div>
                <div className="tag-row" style={{ marginBottom: 0 }}>
                  <span className="tag-pill">Activity: {profileDrawer.summary?.activity_count ?? 0}</span>
                  <span className="tag-pill">Friends: {profileDrawer.summary?.friends_count ?? 0}</span>
                  <span className="tag-pill">Reports: {profileDrawer.summary?.reports_received ?? 0}</span>
                  <span className="tag-pill">Spam flag: {profileDrawer.profile.spam_review_status}</span>
                </div>
                {(profileDrawer.profile.interests || []).length > 0 && (
                  <div className="tag-row" style={{ marginBottom: 0 }}>
                    {profileDrawer.profile.interests.map((i) => <span key={i} className="tag-pill">{i}</span>)}
                  </div>
                )}
                {profileDrawer.moderation_history?.length > 0 && (
                  <div>
                    <div className="field-label">Account Moderation History</div>
                    <div className="admin-feed-list" style={{ maxHeight: 150 }}>
                      {profileDrawer.moderation_history.map((h) => (
                        <div key={h.id} className="admin-feed-row">
                          <span style={{ fontSize: 12 }}>{h.action_type} by {h.admin_email}</span>
                          <span className="page-sub" style={{ fontSize: 11 }}>{formatRelativeDate(h.created_at)}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
