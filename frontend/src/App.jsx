import React, { useEffect, useRef, useState } from "react";
import { apiGet, apiPost, buildRealtimeWsUrl, loadStoredSession, saveStoredSession } from "./api";
import xyzCrest from "./assets/xyz-university-crest.png";
import { AdminAnalyticsView } from "./components/AdminAnalyticsView";
import { ADMIN_SIDEBAR_SECTIONS } from "./components/admin/AdminDashboardShell";
import { AssistantView } from "./components/AssistantView";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { FeedView } from "./components/FeedView";
import { FloatingChatbot } from "./components/FloatingChatbot";
import { FriendsZoneView } from "./components/FriendsZoneView";
import { GroupsView } from "./components/GroupsView";
import { HomeView } from "./components/HomeView";
import { LandingAuth } from "./components/LandingAuth";
import { LibraryView } from "./components/LibraryView";
import { MessagesView } from "./components/MessagesView";
import { NotificationsBell } from "./components/NotificationsBell";
import { OnboardingModal } from "./components/OnboardingModal";
import { ResearchersView } from "./components/ResearchersView";
import { SettingsView } from "./components/SettingsView";
import { ShareModal } from "./components/ShareModal";
import { TrendsMonitoringView } from "./components/TrendsMonitoringView";
import { UnifiedSearchView } from "./components/UnifiedSearchView";
import { UserProfileView } from "./components/UserProfileView";
import { setStoredChatId } from "./utils/chatHelpers";

const WORKSPACE_NAV_GROUPS = [
  {
    heading: "Discover",
    items: [
      { id: "home", label: "Home" },
      { id: "feed", label: "Research Feed" },
      { id: "search", label: "Unified Search" },
      { id: "trends", label: "Research Trends" },
    ],
  },
  {
    heading: "Knowledge & AI",
    items: [
      { id: "library", label: "Paper Library" },
      { id: "assistant", label: "AI Assistant" },
    ],
  },
  {
    heading: "Connect",
    items: [
      { id: "researchers", label: "Researchers" },
      { id: "friends", label: "Friends Zone" },
      { id: "messages", label: "Messages" },
      { id: "groups", label: "Research Groups" },
    ],
  },
  {
    heading: "Account",
    items: [
      { id: "profile", label: "My Profile" },
      { id: "settings", label: "Settings" },
    ],
  },
];

const BASE_NAV_ITEMS = WORKSPACE_NAV_GROUPS.flatMap((g) => g.items);

const ADMIN_NAV_ITEMS = [
  { id: "analytics", label: "Dashboard" },
  { id: "settings", label: "Settings" },
];

export default function App() {
  const [session, setSession] = useState(() => loadStoredSession());
  const [showLanding, setShowLanding] = useState(() => !loadStoredSession()?.access_token);
  const [adminSection, setAdminSection] = useState(() => {
    const p = typeof window !== "undefined" ? window.location.pathname : "";
    return p.startsWith("/settings") ? "settings" : "overview";
  });
  const [activeTab, setActiveTab] = useState(() => {
    const initialRole = String(loadStoredSession()?.profile?.role || "").toLowerCase();
    const p = typeof window !== "undefined" ? window.location.pathname : "";
    if (initialRole === "admin") {
      return "analytics";
    }
    if (p.startsWith("/home")) return "home";
    if (p.startsWith("/search")) return "search";
    if (p.startsWith("/researchers")) return "researchers";
    if (p.startsWith("/friends")) return "friends";
    if (p.startsWith("/messages")) return "messages";
    if (p.startsWith("/groups")) return "groups";
    if (p.startsWith("/library")) return "library";
    if (p.startsWith("/trends")) return "trends";
    if (p.startsWith("/analytics")) return "analytics";
    if (p.startsWith("/assistant")) return "assistant";
    if (p.startsWith("/profile")) return "profile";
    if (p.startsWith("/settings")) return "settings";
    return "home";
  });
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [botOpen, setBotOpen] = useState(false);

  const [authStatus, setAuthStatus] = useState(null);
  const [health, setHealth] = useState(null);
  const [commonsStats, setCommonsStats] = useState(null);

  const [unreadNotifications, setUnreadNotifications] = useState(0);
  const [unreadMessages, setUnreadMessages] = useState(0);
  const [shareItem, setShareItem] = useState(null);

  const [selectedPaperId, setSelectedPaperId] = useState(() => {
    if (typeof window === "undefined") return null;
    const d = new URLSearchParams(window.location.search).get("ask_doc");
    return d && /^\d+$/.test(d) ? Number(d) : null;
  });
  const [viewerDocId, setViewerDocId] = useState(() => {
    if (typeof window === "undefined") return null;
    const d = new URLSearchParams(window.location.search).get("doc");
    return d && /^\d+$/.test(d) ? Number(d) : null;
  });
  const [initialPostId, setInitialPostId] = useState(() => {
    if (typeof window === "undefined") return null;
    const p = new URLSearchParams(window.location.search).get("post");
    return p && /^\d+$/.test(p) ? Number(p) : null;
  });
  const [profileUserId, setProfileUserId] = useState(() => {
    if (typeof window === "undefined") return "me";
    const m = window.location.pathname.match(/^\/profile\/([^/]+)/);
    return m ? decodeURIComponent(m[1]) : "me";
  });
  const [messagePeerUserId, setMessagePeerUserId] = useState(null);
  const [initialConversationId, setInitialConversationId] = useState(() => {
    if (typeof window === "undefined") return null;
    const c = new URLSearchParams(window.location.search).get("conversation");
    return c && /^\d+$/.test(c) ? Number(c) : null;
  });
  const [initialGroupId, setInitialGroupId] = useState(() => {
    if (typeof window === "undefined") return null;
    const g = new URLSearchParams(window.location.search).get("group");
    return g && /^\d+$/.test(g) ? Number(g) : null;
  });

  const [selectedMemberId, setSelectedMemberId] = useState(null);
  const [feedRefreshKey, setFeedRefreshKey] = useState(0);
  const [toast, setToast] = useState("");
  const toastTimerRef = useRef(null);

  const notify = (msg) => {
    setToast(msg);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(""), 4200);
  };

  useEffect(() => {
    apiGet("/auth/status").then(setAuthStatus).catch(() => {});
    apiGet("/health").then(setHealth).catch(() => {});
    apiGet("/commons/stats").then(setCommonsStats).catch(() => {});

    const stored = loadStoredSession();
    if (stored?.access_token) {
      apiGet("/auth/me")
        .then((profile) => {
          const next = { access_token: stored.access_token, profile };
          saveStoredSession(next);
          setSession(next);
          setShowLanding(false);
        })
        .catch(() => {
          saveStoredSession(null);
          setSession(null);
          setShowLanding(true);
        });
    }

    const onUnauth = () => {
      saveStoredSession(null);
      setStoredChatId(null);
      setSelectedPaperId(null);
      setBotOpen(false);
      setSession(null);
      setShowLanding(true);
    };
    window.addEventListener("crc:unauthorized", onUnauth);
    return () => window.removeEventListener("crc:unauthorized", onUnauth);
  }, []);

  // Live WebSocket + notification/DM counters (normal users only; admins stay scoped to Admin Console)
  useEffect(() => {
    const token = session?.access_token;
    const isAdminSession = String(session?.profile?.role || "").toLowerCase() === "admin";
    if (!token || isAdminSession) return undefined;

    const refreshCounters = () => {
      apiGet("/notifications?limit=1")
        .then((r) => {
          if (typeof r?.unread_count === "number") setUnreadNotifications(r.unread_count);
        })
        .catch(() => {});
      apiGet("/messages/conversations")
        .then((rows) => {
          if (Array.isArray(rows)) {
            setUnreadMessages(rows.reduce((sum, c) => sum + Number(c.unread_count || 0), 0));
          }
        })
        .catch(() => {});
    };
    refreshCounters();

    let ws = null;
    let closedByCleanup = false;
    let reconnectTimer = null;
    let pingTimer = null;
    let backoffMs = 1500;

    const connectWs = () => {
      const wsUrl = buildRealtimeWsUrl(token);
      if (!wsUrl) return;
      try {
        ws = new WebSocket(wsUrl);
      } catch {
        return;
      }
      ws.onopen = () => {
        backoffMs = 1500;
        pingTimer = setInterval(() => {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: "ping" }));
          }
        }, 25000);
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          window.dispatchEvent(new CustomEvent("crc:ws_event", { detail: msg }));
          if (msg.type === "notification") {
            setUnreadNotifications((n) => n + 1);
            if (msg.notification?.title) notify(msg.notification.title);
          } else if (msg.type === "dm_message") {
            refreshCounters();
          }
        } catch {
          // Ignore malformed frame
        }
      };
      ws.onclose = () => {
        if (pingTimer) clearInterval(pingTimer);
        if (!closedByCleanup) {
          reconnectTimer = setTimeout(connectWs, Math.min(backoffMs, 15000));
          backoffMs *= 2;
        }
      };
    };
    connectWs();
    const fallbackTimer = setInterval(refreshCounters, 20000);

    return () => {
      closedByCleanup = true;
      if (pingTimer) clearInterval(pingTimer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      clearInterval(fallbackTimer);
      if (ws) ws.close();
    };
  }, [session?.access_token, session?.profile?.role]);

  const navigateTab = (tabId, customPath = null) => {
    setActiveTab(tabId);
    setMobileMenuOpen(false);
    if (typeof window !== "undefined") {
      const nextPath = customPath || `/${tabId}`;
      if (window.location.pathname !== nextPath) {
        window.history.replaceState(null, "", nextPath);
      }
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  };

  useEffect(() => {
    const role = String(session?.profile?.role || "").toLowerCase();
    if (role === "admin" && activeTab !== "analytics" && activeTab !== "settings") {
      navigateTab("analytics");
    }
  }, [session?.profile?.role, activeTab]);

  const handleOpenProfile = (uid = "me") => {
    const clean = uid || "me";
    setProfileUserId(clean);
    navigateTab("profile", `/profile/${encodeURIComponent(clean)}`);
  };

  const handleOpenMessageUser = (uid) => {
    if (!uid) return;
    setMessagePeerUserId(uid);
    navigateTab("messages");
  };

  const handleNavigateNotificationLink = (linkPath) => {
    const raw = String(linkPath || "");
    if (raw.startsWith("/friends")) {
      navigateTab("friends");
    } else if (raw.startsWith("/messages")) {
      const m = raw.match(/conversation=(\d+)/);
      if (m) setInitialConversationId(Number(m[1]));
      navigateTab("messages");
    } else if (raw.startsWith("/groups")) {
      const m = raw.match(/group=(\d+)/);
      if (m) setInitialGroupId(Number(m[1]));
      navigateTab("groups");
    } else if (raw.startsWith("/profile/")) {
      const uid = raw.slice("/profile/".length).split("?")[0];
      handleOpenProfile(decodeURIComponent(uid));
    } else if (raw.startsWith("/feed")) {
      const m = raw.match(/post=(\d+)/);
      if (m) setInitialPostId(Number(m[1]));
      navigateTab("feed");
    } else if (raw.startsWith("/library")) {
      const m = raw.match(/doc=(\d+)/);
      if (m) setViewerDocId(Number(m[1]));
      navigateTab("library");
    } else {
      navigateTab("home");
    }
  };

  const handleSignedIn = (newSession) => {
    saveStoredSession(newSession);
    setStoredChatId(null);
    setSelectedPaperId(null);
    setBotOpen(false);
    setSession(newSession);
    setShowLanding(false);
    const nextRole = String(newSession?.profile?.role || "").toLowerCase();
    navigateTab(nextRole === "admin" ? "analytics" : "home");
  };

  const handleSignOut = async () => {
    await apiPost("/auth/logout").catch(() => {});
    saveStoredSession(null);
    setStoredChatId(null);
    setSelectedPaperId(null);
    setBotOpen(false);
    setUnreadNotifications(0);
    setUnreadMessages(0);
    setSession(null);
    setShowLanding(true);
    if (typeof window !== "undefined" && window.location.pathname !== "/") {
      window.history.replaceState(null, "", "/");
    }
  };

  const handleOpenPaper = (paperId) => {
    setViewerDocId(paperId);
    navigateTab("library");
  };

  const handleAskDocument = (paperId) => {
    setSelectedPaperId(paperId);
    if (activeTab !== "assistant") {
      setBotOpen(true);
    }
  };

  const handleOpenResearcher = (memberId) => {
    setSelectedMemberId(memberId);
    navigateTab("researchers");
  };

  if (showLanding || !session?.profile) {
    return (
      <LandingAuth
        authStatus={authStatus}
        health={health}
        commonsStats={commonsStats}
        session={session}
        onSignedIn={handleSignedIn}
        onOpenWorkspace={() => {
          setShowLanding(false);
          const nextRole = String(session?.profile?.role || "").toLowerCase();
          navigateTab(
            nextRole === "admin"
              ? (activeTab === "settings" ? "settings" : "analytics")
              : (activeTab || "home")
          );
        }}
      />
    );
  }

  const user = session.profile;
  const isAdmin = String(user?.role || "").toLowerCase() === "admin";
  const navItems = isAdmin ? ADMIN_NAV_ITEMS : BASE_NAV_ITEMS;
  const effectiveTab = isAdmin ? (activeTab === "settings" ? "settings" : "analytics") : activeTab;
  const initials = String(user.full_name || "CU")
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || "")
    .join("") || "CU";

  return (
    <div className="workspace-shell">
      <header className="top-navbar">
        <div className="top-navbar-inner">
          <button
            type="button"
            className="top-brand-btn"
            onClick={() => {
              if (isAdmin) {
                setAdminSection("overview");
                navigateTab("analytics");
              } else {
                navigateTab("home");
              }
            }}
            title="Research Commons for XYZ University"
          >
            <img src={xyzCrest} alt="XYZ University" className="brand-crest-sm" />
            <div>
              <div className="brand-title">Research Commons</div>
              <div className="brand-sub">{isAdmin ? "XYZ University · Admin Console" : "XYZ University"}</div>
            </div>
          </button>

          {!isAdmin ? (
            <button
              type="button"
              className="top-search-trigger"
              onClick={() => navigateTab("search")}
              title="Open Unified Academic Search"
            >
              <span style={{ opacity: 0.75 }}>🔍</span>
              <span>Search papers, topics, authors, or discussions...</span>
            </button>
          ) : (
            <div className="page-sub" style={{ fontSize: 12.5, fontWeight: 500 }}>
              Institutional Research Intelligence &amp; Governance Portal
            </div>
          )}

          <div className="top-nav-right">
            {!isAdmin && (
              <NotificationsBell
                unreadCount={unreadNotifications}
                onUnreadCountChange={setUnreadNotifications}
                onNavigateLink={handleNavigateNotificationLink}
                notify={notify}
              />
            )}

            {!isAdmin && (
              <button
                type="button"
                className="top-llm-pill"
                onClick={() => {
                  if (effectiveTab !== "assistant") setBotOpen((o) => !o);
                }}
                title={health?.llm?.active_model || "Dual Engine AI Assistant"}
              >
                <span className={`status-dot ${health?.llm?.reachable ? "online" : ""}`} />
                <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
                  {health?.llm?.reachable ? "AI Ready" : "AI Local"}
                </span>
              </button>
            )}

            <button
              type="button"
              className="top-user-pill"
              onClick={() => {
                if (isAdmin) {
                  setAdminSection("settings");
                  navigateTab("analytics");
                } else {
                  handleOpenProfile("me");
                }
              }}
              title={isAdmin ? `${user.full_name} · Admin Settings` : `${user.full_name} · View Profile`}
            >
              {user.avatar_url ? (
                <img src={user.avatar_url} alt={user.full_name} className="avatar-circle" style={{ objectFit: "cover" }} />
              ) : (
                <span className="avatar-circle">{initials}</span>
              )}
              <span className="top-user-name">{user.full_name}</span>
            </button>

            <button
              type="button"
              className="btn-ghost top-desktop-only"
              onClick={handleSignOut}
              title="Sign out"
            >
              Sign out
            </button>
            <button
              type="button"
              className="top-mobile-toggle"
              onClick={() => setMobileMenuOpen((o) => !o)}
              aria-label="Toggle navigation menu"
            >
              {mobileMenuOpen ? "✕" : "☰"}
            </button>
          </div>
        </div>

        {mobileMenuOpen && (
          <div className="top-mobile-drawer open">
            {isAdmin ? (
              ADMIN_SIDEBAR_SECTIONS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`top-nav-pill ${adminSection === item.id ? "active" : ""}`}
                  style={{ justifyContent: "flex-start", width: "100%" }}
                  onClick={() => {
                    setAdminSection(item.id);
                    navigateTab("analytics");
                    setMobileMenuOpen(false);
                  }}
                >
                  {item.num}. {item.label}
                </button>
              ))
            ) : (
              navItems.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`top-nav-pill ${effectiveTab === item.id && (item.id !== "profile" || profileUserId === "me") ? "active" : ""}`}
                  style={{ justifyContent: "space-between", width: "100%" }}
                  onClick={() => {
                    if (item.id === "profile") handleOpenProfile("me");
                    else navigateTab(item.id);
                  }}
                >
                  <span>{item.label}</span>
                  {item.id === "messages" && unreadMessages > 0 && (
                    <span className="notif-badge">{unreadMessages}</span>
                  )}
                </button>
              ))
            )}
            <div style={{ display: "flex", gap: 8, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
              {!isAdmin && (
                <button type="button" className="btn-secondary" style={{ flex: 1 }} onClick={() => handleOpenProfile("me")}>
                  My Profile
                </button>
              )}
              <button type="button" className="btn-ghost" onClick={handleSignOut}>
                Sign out
              </button>
            </div>
          </div>
        )}
      </header>

      <main className="app-main">
        <ErrorBoundary
          compact
          onReset={() => {
            setStoredChatId(null);
            if (isAdmin) {
              setAdminSection("overview");
              navigateTab("analytics");
            } else {
              navigateTab("feed");
            }
          }}
        >
          {isAdmin ? (
            <AdminAnalyticsView
              user={user}
              activeSection={adminSection}
              onSelectSection={setAdminSection}
              onUserUpdated={(upd) => {
                const next = { ...session, profile: upd };
                saveStoredSession(next);
                setSession(next);
                setFeedRefreshKey((k) => k + 1);
              }}
              notify={notify}
            />
          ) : (
            <div className="user-workspace-layout">
              <aside className="user-sidebar" aria-label="Workspace navigation">
                <div className="user-sidebar-scroll">
                  {WORKSPACE_NAV_GROUPS.map((group) => (
                    <div key={group.heading} className="user-sidebar-group">
                      <div className="user-sidebar-heading">{group.heading}</div>
                      {group.items.map((item) => {
                        const isActive =
                          effectiveTab === item.id &&
                          (item.id !== "profile" || profileUserId === "me");
                        return (
                          <button
                            key={item.id}
                            type="button"
                            className={`user-sidebar-link ${isActive ? "active" : ""}`}
                            onClick={() => {
                              if (item.id === "profile") handleOpenProfile("me");
                              else navigateTab(item.id);
                            }}
                          >
                            <span className="truncate">{item.label}</span>
                            {item.id === "messages" && unreadMessages > 0 && (
                              <span className="notif-badge" style={{ marginLeft: "auto" }}>
                                {unreadMessages}
                              </span>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  ))}
                </div>

                <div className="user-sidebar-footer">
                  <div className="user-sidebar-meta">
                    <span className={`status-dot ${health?.llm?.reachable ? "online" : ""}`} />
                    <span className="truncate">
                      {health?.llm?.reachable ? "AI Engine Connected" : "Local Campus Mode"}
                    </span>
                  </div>
                </div>
              </aside>

              <div className="user-main-pane">
                {effectiveTab === "home" && (
                  <HomeView
                    user={user}
                    commonsStats={commonsStats}
                    unreadNotifications={unreadNotifications}
                    unreadMessages={unreadMessages}
                    onNavigate={navigateTab}
                    onOpenProfile={handleOpenProfile}
                    onOpenPaper={handleOpenPaper}
                    notify={notify}
                  />
                )}
                {effectiveTab === "feed" && (
                  <FeedView
                    key={`feed-${feedRefreshKey}`}
                    user={user}
                    initialPostId={initialPostId}
                    onClearInitialPost={() => setInitialPostId(null)}
                    onOpenPaper={handleOpenPaper}
                    onAskPaper={handleAskDocument}
                    onOpenResearcher={handleOpenResearcher}
                    onShareItem={setShareItem}
                    notify={notify}
                  />
                )}
                {effectiveTab === "search" && (
                  <UnifiedSearchView
                    onOpenPaper={handleOpenPaper}
                    onAskPaper={handleAskDocument}
                    onOpenResearcher={handleOpenResearcher}
                    onOpenFullProfile={handleOpenProfile}
                    onOpenPost={(postId) => {
                      setInitialPostId(postId);
                      navigateTab("feed");
                    }}
                    onStartMessage={handleOpenMessageUser}
                    onShareItem={setShareItem}
                    notify={notify}
                  />
                )}
                {effectiveTab === "researchers" && (
                  <ResearchersView
                    selectedMemberId={selectedMemberId}
                    onSelectMemberId={setSelectedMemberId}
                    onOpenFullProfile={handleOpenProfile}
                    onStartMessage={handleOpenMessageUser}
                    onShareItem={setShareItem}
                    onOpenPaper={handleOpenPaper}
                    onOpenPost={(postId) => {
                      setInitialPostId(postId);
                      navigateTab("feed");
                    }}
                    notify={notify}
                  />
                )}
                {effectiveTab === "friends" && (
                  <FriendsZoneView
                    user={user}
                    onOpenProfile={handleOpenProfile}
                    onStartMessage={handleOpenMessageUser}
                    notify={notify}
                  />
                )}
                {effectiveTab === "messages" && (
                  <MessagesView
                    user={user}
                    initialPeerUserId={messagePeerUserId}
                    initialConversationId={initialConversationId}
                    onClearInitialTarget={() => {
                      setMessagePeerUserId(null);
                      setInitialConversationId(null);
                    }}
                    onOpenProfile={handleOpenProfile}
                    onOpenPaper={handleOpenPaper}
                    onOpenPost={(postId) => {
                      setInitialPostId(postId);
                      navigateTab("feed");
                    }}
                    onUnreadDelta={setUnreadMessages}
                    notify={notify}
                  />
                )}
                {effectiveTab === "groups" && (
                  <GroupsView
                    user={user}
                    initialGroupId={initialGroupId}
                    onClearInitialGroup={() => setInitialGroupId(null)}
                    onOpenProfile={handleOpenProfile}
                    onOpenPaper={handleOpenPaper}
                    onOpenPost={(postId) => {
                      setInitialPostId(postId);
                      navigateTab("feed");
                    }}
                    onShareItem={setShareItem}
                    notify={notify}
                  />
                )}
                {effectiveTab === "library" && (
                  <LibraryView
                    initialDocId={viewerDocId}
                    onClearInitialDoc={() => setViewerDocId(null)}
                    onAskDocument={handleAskDocument}
                    onShareItem={setShareItem}
                    commonsStats={commonsStats}
                    notify={notify}
                  />
                )}
                {effectiveTab === "trends" && (
                  <TrendsMonitoringView
                    user={user}
                    onOpenPost={(postId) => {
                      setInitialPostId(postId);
                      navigateTab("feed");
                    }}
                    notify={notify}
                  />
                )}
                {effectiveTab === "analytics" && (
                  <AdminAnalyticsView
                    user={user}
                    onOpenPaper={handleOpenPaper}
                    onOpenResearcher={handleOpenResearcher}
                    notify={notify}
                  />
                )}
                {effectiveTab === "assistant" && (
                  <AssistantView
                    selectedPaperId={selectedPaperId}
                    onSelectPaperId={setSelectedPaperId}
                    health={health}
                    notify={notify}
                  />
                )}
                {effectiveTab === "profile" && (
                  <UserProfileView
                    targetUserId={profileUserId}
                    currentUser={user}
                    onOpenSettings={() => navigateTab("settings")}
                    onOpenMessageUser={handleOpenMessageUser}
                    onOpenPaper={handleOpenPaper}
                    onOpenPost={(postId) => {
                      setInitialPostId(postId);
                      navigateTab("feed");
                    }}
                    onOpenProfile={handleOpenProfile}
                    onShareItem={setShareItem}
                    notify={notify}
                  />
                )}
                {effectiveTab === "settings" && (
                  <SettingsView
                    user={user}
                    onOpenMyProfile={() => handleOpenProfile("me")}
                    onUserUpdated={(upd) => {
                      const next = { ...session, profile: upd };
                      saveStoredSession(next);
                      setSession(next);
                      setFeedRefreshKey((k) => k + 1);
                    }}
                    notify={notify}
                  />
                )}
              </div>
            </div>
          )}
        </ErrorBoundary>
      </main>

      {!isAdmin && !user.onboarding_completed && (
        <OnboardingModal
          onCompleted={(res) => {
            const names = (res?.interests || []).map((x) => x.name);
            const updatedUser = { ...user, interests: names, onboarding_completed: true };
            const next = { ...session, profile: updatedUser };
            saveStoredSession(next);
            setSession(next);
            setFeedRefreshKey((k) => k + 1);
            notify("Welcome! Your personalized feed is ready.");
          }}
        />
      )}

      {!isAdmin && shareItem && (
        <ShareModal
          item={shareItem}
          onClose={() => setShareItem(null)}
          notify={notify}
        />
      )}

      {!isAdmin && effectiveTab !== "assistant" && (
        <ErrorBoundary
          compact
          onReset={() => {
            setStoredChatId(null);
            setBotOpen(false);
          }}
        >
          <FloatingChatbot
            open={botOpen}
            onToggle={setBotOpen}
            selectedPaperId={selectedPaperId}
            onSelectPaperId={setSelectedPaperId}
            onExpandWorkspace={() => {
              setBotOpen(false);
              navigateTab("assistant");
            }}
            health={health}
            notify={notify}
          />
        </ErrorBoundary>
      )}

      {toast && <div className="toast-banner">{toast}</div>}
    </div>
  );
}
