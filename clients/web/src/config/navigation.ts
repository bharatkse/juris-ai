import type { LucideIcon } from "lucide-react";
import {
  BarChart3,
  Bell,
  BookOpen,
  Brain,
  Cpu,
  CircleHelp,
  Download,
  FileText,
  FolderInput,
  FolderKanban,
  KeyRound,
  LayoutDashboard,
  LayoutGrid,
  List,
  Lock,
  LogOut,
  MessageSquare,
  Moon,
  Palette,
  Pencil,
  Pin,
  PinOff,
  Plug,
  Plus,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  SquarePen,
  Sun,
  Trash2,
  Upload,
  User,
} from "lucide-react";

import { HIDDEN_SETTINGS_PAGE_IDS } from "@/config/hidden-pages";
import { PAGES } from "@/config/pages";
import type { Capabilities } from "@/features/auth/capabilities";

/** Stroke for every lucide icon (lint-enforced; the logo mark is the one exception). */
export const ICON_STROKE = 1.75;
export const ICON_SIZE = 18;

/**
 * Icon size by role. Use these instead of raw `size-*` classes on icons:
 * nav 18 (sidebar and app chrome), inline and menu 16 (buttons, menus, text),
 * chip 14 (chips, badges, small message actions), empty 20 (empty, error and
 * dialog state glyphs).
 */
export const ICON_SIZES = {
  nav: "size-nav-icon",
  inline: "size-4",
  menu: "size-4",
  chip: "size-3.5",
  empty: "size-5",
} as const;

export type IconRole = keyof typeof ICON_SIZES;

export const ICONS = {
  newChat: SquarePen,
  search: Search,
  library: BookOpen,
  matters: FolderKanban,
  chambers: LayoutDashboard,
  conversation: MessageSquare,
  pinned: Pin,
  unpin: PinOff,
  plus: Plus,
  profile: User,
  settings: Settings,
  memory: Brain,
  appearanceLight: Sun,
  appearanceDark: Moon,
  appearance: Palette,
  integrations: Plug,
  permissions: ShieldCheck,
  privacy: Lock,
  usage: BarChart3,
  models: Cpu,
  apiKeys: KeyRound,
  notifications: Bell,
  help: CircleHelp,
  admin: ShieldAlert,
  system: SlidersHorizontal,
  signOut: LogOut,
  rename: Pencil,
  moveToMatter: FolderInput,
  delete: Trash2,
  file: FileText,
  grid: LayoutGrid,
  list: List,
  upload: Upload,
  download: Download,
} as const;

export type IconName = keyof typeof ICONS;

export function navIcon(name: IconName): LucideIcon {
  return ICONS[name];
}

export interface WorkNavItem {
  id: "new-chat" | "search" | "library" | "matters" | "chambers";
  label: string;
  icon: IconName;
  href?: string;
  action?: "new-chat" | "search";
  match: (pathname: string) => boolean;
}

export const WORK_NAV: readonly WorkNavItem[] = [
  {
    id: "new-chat",
    label: "New chat",
    icon: "newChat",
    href: "/app",
    action: "new-chat",
    match: (pathname) => pathname === "/app",
  },
  {
    id: "search",
    label: "Search",
    icon: "search",
    action: "search",
    match: () => false,
  },
  {
    id: "library",
    label: PAGES.library.title,
    icon: "library",
    href: "/library",
    match: (pathname) =>
      pathname === "/library" ||
      pathname.startsWith("/library/") ||
      pathname.startsWith("/app/library") ||
      pathname.startsWith("/app/documents") ||
      pathname === "/documents",
  },
  {
    id: "matters",
    label: PAGES.matters.title,
    icon: "matters",
    href: "/matters",
    match: (pathname) =>
      pathname === "/matters" || pathname.startsWith("/matters/"),
  },
  {
    id: "chambers",
    label: PAGES.chambers.title,
    icon: "chambers",
    href: "/chambers",
    match: (pathname) => pathname === "/chambers",
  },
] as const;

export const SIDEBAR_SECTIONS = {
  pinned: { id: "pinned", label: "Pinned" },
  chats: { id: "chats-and-tasks", label: "Chats and tasks" },
} as const;

export interface SettingsNavItem {
  id:
    | "profile"
    | "general"
    | "appearance"
    | "memory"
    | "notifications"
    | "integrations"
    | "permissions"
    | "privacy"
    | "usage"
    | "models"
    | "api-keys"
    | "system"
    | "help"
    | "admin";
  href: string;
  label: string;
  icon: IconName;
}

export const SETTINGS_NAV: readonly SettingsNavItem[] = [
  {
    id: "profile",
    href: "/settings/profile",
    label: PAGES.profile.title,
    icon: "profile",
  },
  {
    id: "general",
    href: "/settings/general",
    label: PAGES.general.title,
    icon: "settings",
  },
  {
    id: "appearance",
    href: "/settings/appearance",
    label: PAGES.appearance.title,
    icon: "appearance",
  },
  { id: "memory", href: "/settings/memory", label: PAGES.memory.title, icon: "memory" },
  {
    id: "notifications",
    href: "/settings/notifications",
    label: PAGES.notifications.title,
    icon: "notifications",
  },
  {
    id: "integrations",
    href: "/settings/integrations",
    label: PAGES.integrations.title,
    icon: "integrations",
  },
  {
    id: "permissions",
    href: "/settings/permissions",
    label: PAGES.permissions.title,
    icon: "permissions",
  },
  {
    id: "privacy",
    href: "/settings/privacy",
    label: PAGES.privacy.title,
    icon: "privacy",
  },
  { id: "usage", href: "/settings/usage", label: PAGES.usage.title, icon: "usage" },
  { id: "models", href: "/settings/models", label: PAGES.models.title, icon: "models" },
  {
    id: "api-keys",
    href: "/settings/api-keys",
    label: PAGES.apiKeys.title,
    icon: "apiKeys",
  },
  {
    id: "system",
    href: "/settings/system",
    label: PAGES.system.title,
    icon: "system",
  },
  { id: "help", href: "/settings/help", label: PAGES.help.title, icon: "help" },
  { id: "admin", href: "/settings/admin", label: PAGES.admin.title, icon: "admin" },
] as const;

/** Hidden settings pages: see `config/hidden-pages.ts` (also read by middleware). */
export const HIDDEN_SETTINGS_PAGES: ReadonlySet<SettingsNavItem["id"]> =
  new Set(HIDDEN_SETTINGS_PAGE_IDS);

export function isSettingsPageHidden(id: SettingsNavItem["id"]): boolean {
  return HIDDEN_SETTINGS_PAGES.has(id);
}

export function visibleSettingsNav(
  capabilities: Capabilities,
): SettingsNavItem[] {
  return SETTINGS_NAV.filter((item) => {
    if (isSettingsPageHidden(item.id)) return false;
    // Same gates as the profile menu.
    if (item.id === "permissions") return capabilities.permissions;
    if (item.id === "admin") return capabilities.admin;
    // Runtime settings: only for users whose role grants manage_settings
    // (from GET /capabilities).
    if (item.id === "system") return capabilities.manageSettings === true;
    // Models: shared keys for managers; a user's own models while allowed.
    if (item.id === "models") {
      return (
        capabilities.manageSettings === true ||
        capabilities.llmUserOverrides === true
      );
    }
    return true;
  });
}

export function isSettingsPathActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

export type ProfileMenuAction =
  | {
      kind: "link";
      href: string;
      label: string;
      id: string;
      icon: IconName;
      group: "account" | "workspace" | "system";
    }
  | {
      kind: "appearance";
      id: "appearance";
      label: string;
      icon: IconName;
      group: "account";
    }
  | {
      kind: "signout";
      id: "signout";
      label: string;
      icon: IconName;
      group: "session";
    };

export function profileMenuItems(
  capabilities: Capabilities,
): ProfileMenuAction[] {
  const items: ProfileMenuAction[] = [
    {
      kind: "link",
      id: "profile",
      href: "/settings/profile",
      label: "Profile",
      icon: "profile",
      group: "account",
    },
    {
      kind: "link",
      id: "settings",
      href: "/settings/general",
      label: "Settings",
      icon: "settings",
      group: "account",
    },
    {
      kind: "link",
      id: "memory",
      href: "/settings/memory",
      label: "Memory settings",
      icon: "memory",
      group: "account",
    },
    {
      kind: "appearance",
      id: "appearance",
      label: "Appearance",
      icon: "appearanceLight",
      group: "account",
    },
  ];
  if (!isSettingsPageHidden("integrations")) {
    items.push({
      kind: "link",
      id: "integrations",
      href: "/settings/integrations",
      label: "Integrations",
      icon: "integrations",
      group: "workspace",
    });
  }
  if (capabilities.permissions && !isSettingsPageHidden("permissions")) {
    items.push({
      kind: "link",
      id: "permissions",
      href: "/settings/permissions",
      label: "Permissions",
      icon: "permissions",
      group: "workspace",
    });
  }
  items.push({
    kind: "link",
    id: "help",
    href: "/settings/help",
    label: "Help",
    icon: "help",
    group: "system",
  });
  if (capabilities.admin) {
    items.push({
      kind: "link",
      id: "admin",
      href: "/settings/admin",
      label: "Admin",
      icon: "admin",
      group: "system",
    });
  }
  items.push({
    kind: "signout",
    id: "signout",
    label: "Log out",
    icon: "signOut",
    group: "session",
  });
  return items;
}

export function allNavEntries(): Array<{
  id: string;
  label: string;
  icon: IconName;
}> {
  return [
    ...WORK_NAV.map((item) => ({
      id: item.id,
      label: item.label,
      icon: item.icon,
    })),
    ...SETTINGS_NAV.map((item) => ({
      id: item.id,
      label: item.label,
      icon: item.icon,
    })),
  ];
}
