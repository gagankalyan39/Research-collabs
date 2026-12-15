import React from "react";
import { AdminDashboardShell } from "./admin/AdminDashboardShell";

export function AdminAnalyticsView({
  user,
  activeSection = "overview",
  onSelectSection,
  onUserUpdated,
  notify,
}) {
  return (
    <AdminDashboardShell
      user={user}
      activeSection={activeSection}
      onSelectSection={onSelectSection}
      onUserUpdated={onUserUpdated}
      notify={notify}
    />
  );
}
