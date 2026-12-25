import type { Metadata } from "next";

/**
 * Every page's name, said once. The page's `<h1>` (`PageHeader`, or
 * `SettingsSection level={1}`), its document `<title>` (`pageMetadata`,
 * or `useDocumentTitle` for a name that comes with the data) and its nav
 * label all read it from here. The shell's top bar carries no title: only
 * the menu button and the profile menu (below md).
 */
export interface PageMeta {
  title: string;
  /** The line under the `<h1>`. */
  description?: string;
}

export const APP_NAME = "Juris AI";

export const PAGES = {
  newChat: { title: "New conversation" },
  /** Until the conversation's own title loads. */
  conversation: { title: "Conversation" },
  approvals: {
    title: "Approvals",
    description:
      "Approvals appear in your chat when the assistant needs your go-ahead.",
  },
  dashboard: {
    title: "Dashboard",
    description: "Your recent chats, matters and activity.",
  },
  library: { title: "Library" },
  /** Until the document's name loads. */
  document: { title: "Document" },
  matters: {
    title: "Matters",
    description: "Group chats, instructions, and knowledge.",
  },
  /** Until the matter's name loads. */
  matter: { title: "Matter" },
  profile: { title: "Profile" },
  general: { title: "General" },
  appearance: { title: "Appearance" },
  memory: {
    title: "Memory",
    description: "Facts the assistant can reuse across conversations.",
  },
  notifications: { title: "Notifications" },
  integrations: { title: "Integrations" },
  permissions: { title: "Permissions" },
  privacy: { title: "Data & privacy" },
  apiKeys: { title: "API keys" },
  help: { title: "Help" },
  admin: { title: "Admin" },
  usage: { title: "Usage" },
  models: { title: "Models" },
  system: { title: "System" },
} as const satisfies Record<string, PageMeta>;

export type PageId = keyof typeof PAGES;

/** The browser tab's text for a page name. */
export function documentTitle(title: string): string {
  return `${title} | ${APP_NAME}`;
}

/** `export const metadata = pageMetadata("dashboard")` in a route's page.tsx. */
export function pageMetadata(id: PageId): Metadata {
  return { title: { absolute: documentTitle(PAGES[id].title) } };
}
