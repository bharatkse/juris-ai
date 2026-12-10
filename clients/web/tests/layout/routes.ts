/** Every route the web app serves, with what each layout check needs to know. */
export interface RouteCase {
  path: string;
  /** Screenshot and test name. */
  name: string;
  /** Signed out (landing and auth pages). */
  public?: boolean;
  /** Lands in the chat sidebar shell (profile pinned in the sidebar). */
  workspace?: boolean;
  /** Also captured in dark mode. */
  dark?: boolean;
}

export const ROUTES: readonly RouteCase[] = [
  { path: "/", name: "home", public: true },
  { path: "/login", name: "login", public: true },
  { path: "/register", name: "register", public: true },
  { path: "/app", name: "app", workspace: true, dark: true },
  { path: "/app/c/t1", name: "chat", workspace: true, dark: true },
  { path: "/app/approvals", name: "approvals", workspace: true },
  { path: "/app/documents", name: "app-documents", workspace: true },
  { path: "/app/library", name: "app-library", workspace: true },
  { path: "/app/memory", name: "app-memory" },
  { path: "/app/settings", name: "app-settings" },
  { path: "/documents", name: "documents", workspace: true },
  { path: "/library", name: "library", workspace: true, dark: true },
  { path: "/library/doc1", name: "library-document", workspace: true },
  { path: "/projects", name: "projects", workspace: true },
  { path: "/projects/p1", name: "project", workspace: true },
  { path: "/dashboard", name: "dashboard", workspace: true, dark: true },
  { path: "/settings", name: "settings" },
  { path: "/settings/profile", name: "settings-profile", dark: true },
  { path: "/settings/general", name: "settings-general" },
  { path: "/settings/appearance", name: "settings-appearance" },
  { path: "/settings/memory", name: "settings-memory" },
  { path: "/settings/memory/mem1", name: "settings-memory-item" },
  { path: "/settings/notifications", name: "settings-notifications" },
  { path: "/settings/integrations", name: "settings-integrations" },
  { path: "/settings/permissions", name: "settings-permissions" },
  { path: "/settings/privacy", name: "settings-privacy" },
  { path: "/settings/usage", name: "settings-usage" },
  { path: "/settings/api-keys", name: "settings-api-keys" },
  { path: "/settings/system", name: "settings-system" },
  { path: "/settings/help", name: "settings-help" },
  { path: "/settings/admin", name: "settings-admin" },
];

export const WORKSPACE_ROUTES = ROUTES.filter((route) => route.workspace);
