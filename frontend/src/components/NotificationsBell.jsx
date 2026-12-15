import React, { useEffect, useRef, useState } from "react";
import { apiGet, apiPost, formatRelativeDate } from "../api";

export function NotificationsBell({ unreadCount, onUnreadCountChange, onNavigateLink, notify }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const boxRef = useRef(null);

  const loadNotifications = async () => {
    setLoading(true);
    try {
      const res = await apiGet("/notifications?limit=25");
      setItems(Array.isArray(res?.items) ? res.items : []);
      if (typeof res?.unread_count === "number") {
        onUnreadCountChange?.(res.unread_count);
      }
    } catch {
      // Ignore transient errors
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      loadNotifications();
    }
  }, [open]);

  useEffect(() => {
    const onDocClick = (e) => {
      if (boxRef.current && !boxRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  const handleMarkRead = async (n) => {
    try {
      if (!n.is_read) {
        const res = await apiPost(`/notifications/${n.id}/read`, {});
        setItems((prev) => prev.map((x) => (x.id === n.id ? { ...x, is_read: true } : x)));
        if (typeof res?.unread_count === "number") onUnreadCountChange?.(res.unread_count);
      }
    } catch {
      // Ignore
    }
    setOpen(false);
    if (n.link_path) {
      onNavigateLink?.(n.link_path, n);
    }
  };

  const handleMarkAll = async () => {
    try {
      await apiPost("/notifications/read-all", {});
      setItems((prev) => prev.map((x) => ({ ...x, is_read: true })));
      onUnreadCountChange?.(0);
      notify?.("All notifications marked as read.");
    } catch (err) {
      notify?.(err.message);
    }
  };

  return (
    <div ref={boxRef} style={{ position: "relative" }}>
      <button
        type="button"
        className="top-notif-btn"
        onClick={() => setOpen((v) => !v)}
        aria-label="Notifications"
        title="Notifications"
      >
        <span>🔔</span>
        {unreadCount > 0 && <span className="notif-badge">{unreadCount > 99 ? "99+" : unreadCount}</span>}
      </button>

      {open && (
        <div className="notif-popover">
          <div className="notif-popover-head">
            <span style={{ fontWeight: 700, fontSize: 13.5 }}>Notifications</span>
            <button type="button" className="btn-ghost" style={{ fontSize: 11.5, padding: "4px 8px" }} onClick={handleMarkAll}>
              Mark all read
            </button>
          </div>

          <div className="notif-popover-list">
            {loading && items.length === 0 ? (
              <p className="page-sub" style={{ padding: 14, fontSize: 12.5 }}>Loading alerts...</p>
            ) : items.length === 0 ? (
              <p className="page-sub" style={{ padding: 14, fontSize: 12.5 }}>No notifications yet.</p>
            ) : (
              items.map((n) => (
                <button
                  key={n.id}
                  type="button"
                  className={`notif-item ${n.is_read ? "read" : "unread"}`}
                  onClick={() => handleMarkRead(n)}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8, width: "100%" }}>
                    <span style={{ fontWeight: n.is_read ? 500 : 700, fontSize: 12.8, textAlign: "left" }}>
                      {n.title}
                    </span>
                    {!n.is_read && <span className="notif-unread-dot" />}
                  </div>
                  {n.body && (
                    <div className="page-sub" style={{ fontSize: 11.8, textAlign: "left", marginTop: 2 }}>
                      {n.body}
                    </div>
                  )}
                  <div className="page-sub" style={{ fontSize: 11, textAlign: "left", marginTop: 4 }}>
                    {formatRelativeDate(n.created_at)}
                  </div>
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
