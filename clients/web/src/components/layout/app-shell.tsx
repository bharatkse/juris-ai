"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useState,
  type ReactNode,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import { Menu } from "lucide-react";

import { ConversationSidebar } from "@/components/layout/conversation-sidebar";
import { ProfileMenu } from "@/components/layout/profile-menu";
import { useKeyboardViewport } from "@/components/layout/use-keyboard-viewport";
import { WorkspaceHotkeys } from "@/components/layout/workspace-hotkeys";
import { Button } from "@/components/ui/button";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { SIDEBAR_COLLAPSED_KEY, SIDEBAR_TOGGLE_EVENT } from "@/config/sidebar";
import { AUTH_UNAUTHORIZED_EVENT } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { defaultCapabilities } from "@/features/auth/capabilities";
import { useCurrentUser } from "@/features/auth/use-current-user";
import { rememberWorkspaceRoute } from "@/lib/last-workspace-route";

function readCollapsed(): boolean {
  try {
    return globalThis.localStorage?.getItem(SIDEBAR_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

export function AppShell({ children }: { children: ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [shellReady, setShellReady] = useState(false);
  const pathname = usePathname();
  const router = useRouter();
  const user = useCurrentUser();
  useKeyboardViewport();

  // Before paint: adopt the stored rail state, then release the pre-paint
  // rail from sidebar-script.tsx (globals.css keys off data-shell-ready).
  useLayoutEffect(() => {
    setSidebarCollapsed(readCollapsed());
    setShellReady(true);
  }, []);

  useLayoutEffect(() => {
    if (!shellReady) return;
    const root = document.documentElement;
    root.dataset.shellReady = "1";
    return () => {
      delete root.dataset.shellReady;
    };
  }, [shellReady]);

  useEffect(() => {
    function redirectToLogin() {
      const next = encodeURIComponent(
        `${window.location.pathname}${window.location.search}`,
      );
      router.replace(`/login?next=${next}`);
      router.refresh();
    }

    window.addEventListener(AUTH_UNAUTHORIZED_EVENT, redirectToLogin);
    if (user.error instanceof ApiError && user.error.httpStatus === 401) {
      redirectToLogin();
    }

    return () =>
      window.removeEventListener(AUTH_UNAUTHORIZED_EVENT, redirectToLogin);
  }, [router, user.error]);

  // Pathname only: a ?prompt= query must not be replayed on "Back to chat".
  useEffect(() => {
    rememberWorkspaceRoute(pathname);
  }, [pathname]);

  const toggleCollapsed = useCallback(() => {
    setSidebarCollapsed((current) => {
      const next = !current;
      try {
        globalThis.localStorage?.setItem(
          SIDEBAR_COLLAPSED_KEY,
          next ? "1" : "0",
        );
      } catch {
        /* ignore */
      }
      if (next) document.documentElement.dataset.sidebar = "collapsed";
      else delete document.documentElement.dataset.sidebar;
      return next;
    });
  }, []);

  // ⌘/Ctrl+B (WorkspaceHotkeys): rail on desktop, drawer on mobile.
  useEffect(() => {
    function onToggle() {
      if (window.matchMedia("(min-width: 768px)").matches) toggleCollapsed();
      else setSidebarOpen((open) => !open);
    }
    window.addEventListener(SIDEBAR_TOGGLE_EVENT, onToggle);
    return () => window.removeEventListener(SIDEBAR_TOGGLE_EVENT, onToggle);
  }, [toggleCollapsed]);

  return (
    // --app-height: the visible height while an on-screen keyboard is up
    // (useKeyboardViewport); otherwise the dynamic viewport height.
    <div className="flex h-[var(--app-height,100dvh)] overflow-hidden bg-background">
      <WorkspaceHotkeys />
      <ConversationSidebar
        open={sidebarOpen}
        collapsed={sidebarCollapsed}
        onClose={() => setSidebarOpen(false)}
        onToggleCollapsed={toggleCollapsed}
        user={user.data}
        userLoading={user.isPending}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Navigation and the profile only: each page shows its own name
            (config/pages.ts), so the bar exists below md alone. */}
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 px-3 sm:px-4 md:hidden">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-9 shrink-0"
            aria-controls="conversation-sidebar"
            aria-expanded={sidebarOpen}
            aria-label="Open sidebar"
            onClick={() => setSidebarOpen(true)}
          >
            <Menu
              className={ICON_SIZES.nav}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
          </Button>
          <ProfileMenu
            user={user.data}
            loading={user.isPending}
            avatarOnly
            placement="down"
            capabilities={defaultCapabilities()}
          />
        </header>

        <main id="main-content" className="min-h-0 flex-1 overflow-hidden">
          {children}
        </main>
      </div>
    </div>
  );
}
