"use client";

import { useRouter } from "next/navigation";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { createPortal } from "react-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { toast } from "sonner";

import { MenuItem } from "@/components/layout/menu-item";
import { NavIcon } from "@/components/layout/nav-item";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  ICON_SIZES,
  ICON_STROKE,
  ICONS,
  profileMenuItems,
} from "@/config/navigation";
import {
  defaultCapabilities,
  type Capabilities,
} from "@/features/auth/capabilities";
import { currentUserQueryKey } from "@/features/auth/use-current-user";
import { useTheme } from "@/features/theme/provider";
import { clearLocalUserData } from "@/features/workspace/clear-local";
import { apiFetch } from "@/lib/api/client";
import { cn, getInitials } from "@/lib/utils";
import type { User } from "@/types/api";

const ITEM_SELECTOR = "[data-profile-menu-item='true']";

export function ProfileMenu({
  user,
  loading = false,
  compact = false,
  avatarOnly = false,
  placement = "up",
  capabilities = defaultCapabilities(),
}: {
  user?: User;
  loading?: boolean;
  /** Collapsed rail (md+): avatar only; the menu opens to the right. */
  compact?: boolean;
  /** Avatar only at every breakpoint (mobile header). */
  avatarOnly?: boolean;
  /** `up` from the sidebar bottom, `down` from a header. */
  placement?: "up" | "down";
  capabilities?: Capabilities;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { theme, setTheme, resolvedTheme } = useTheme();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  // The menu renders in a portal: the sidebar clips overflow and is
  // transformed (drawer), which would clip even a fixed-position menu.
  const [menuStyle, setMenuStyle] = useState<CSSProperties | null>(null);
  const menuId = useId();
  const items = useMemo(() => profileMenuItems(capabilities), [capabilities]);

  const logout = useMutation({
    mutationFn: () =>
      apiFetch<{ authenticated: boolean }>("/api/auth/logout", {
        method: "POST",
      }),
    onSuccess: () => {
      clearLocalUserData(user?.id);
      queryClient.removeQueries({ queryKey: currentUserQueryKey });
      router.replace("/login");
      router.refresh();
    },
    onError: () => toast.error("Could not log out. Please try again."),
  });

  const currentTheme =
    theme === "dark" || theme === "light"
      ? theme
      : resolvedTheme === "dark" || resolvedTheme === "light"
        ? resolvedTheme
        : "light";

  useEffect(() => {
    if (!open) return;

    function onPointerDown(event: MouseEvent) {
      const target = event.target as Node;
      if (
        !rootRef.current?.contains(target) &&
        !menuRef.current?.contains(target)
      ) {
        setOpen(false);
      }
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        buttonRef.current?.focus();
        return;
      }
      const focusable = menuItems();
      if (focusable.length === 0) return;
      const index = focusable.indexOf(document.activeElement as HTMLElement);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        const next = focusable[(index + 1 + focusable.length) % focusable.length];
        next?.focus();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        const next = focusable[(index - 1 + focusable.length) % focusable.length];
        next?.focus();
      } else if (event.key === "Home") {
        event.preventDefault();
        focusable[0]?.focus();
      } else if (event.key === "End") {
        event.preventDefault();
        focusable[focusable.length - 1]?.focus();
      } else if (event.key === "Tab") {
        event.preventDefault();
        if (event.shiftKey) {
          focusable[(index - 1 + focusable.length) % focusable.length]?.focus();
        } else {
          focusable[(index + 1) % focusable.length]?.focus();
        }
      }
    }

    function onResize() {
      setOpen(false);
    }

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  useLayoutEffect(() => {
    if (!open || !buttonRef.current) {
      setMenuStyle(null);
      return;
    }
    const rect = buttonRef.current.getBoundingClientRect();
    const gap = 8;
    const width = 256;
    const rail = compact && window.matchMedia("(min-width: 768px)").matches;
    if (rail) {
      setMenuStyle({
        left: rect.right + gap,
        bottom: window.innerHeight - rect.bottom,
        width,
      });
    } else if (placement === "down") {
      setMenuStyle({
        top: rect.bottom + gap,
        right: Math.max(gap, window.innerWidth - rect.right),
        width,
        maxHeight: window.innerHeight - rect.bottom - gap * 2,
      });
    } else {
      setMenuStyle({
        left: rect.left,
        bottom: window.innerHeight - rect.top + gap,
        width: Math.max(rect.width, 224),
        maxHeight: rect.top - gap * 2,
      });
    }
  }, [open, compact, placement]);

  useEffect(() => {
    if (open && menuStyle) menuItems()[0]?.focus();
  }, [open, menuStyle]);

  function menuItems(): HTMLElement[] {
    return Array.from(
      menuRef.current?.querySelectorAll<HTMLElement>(ITEM_SELECTOR) ?? [],
    );
  }

  if (loading) {
    return (
      <div className="flex h-10 items-center gap-2.5 px-2.5" aria-label="Loading account">
        <Skeleton className="size-8 shrink-0 rounded-full" />
        <div className={cn("flex-1 space-y-2", compact && "md:hidden")}>
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-2.5 w-32" />
        </div>
      </div>
    );
  }

  const displayName =
    [user?.first_name, user?.last_name].filter(Boolean).join(" ") ||
    user?.email ||
    "Juris user";

  const groups = ["account", "workspace", "system", "session"] as const;

  return (
    <div className="relative" ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        className={cn(
          "group/nav flex h-10 w-full items-center gap-2.5 rounded-lg px-2.5 text-sidebar-foreground outline-none transition-colors hover:bg-hover focus-visible:ring-2 focus-visible:ring-ring md:h-9",
          compact && "md:h-9 md:w-10 md:justify-center md:px-0",
          avatarOnly && "size-9 justify-center px-0 md:size-9",
        )}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        data-rail-tip={compact ? displayName : undefined}
        title={avatarOnly ? displayName : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        <span
          className="grid size-8 shrink-0 place-items-center rounded-full border border-sidebar-border bg-hover text-caption font-semibold"
          aria-hidden="true"
        >
          {getInitials(user?.first_name, user?.last_name, user?.email)}
        </span>
        <span
          // The button's name comes from this text (no aria-label, so axe's
          // label-content-name-mismatch holds); in the rail and avatar-only
          // forms it stays for screen readers only.
          className={cn(
            "min-w-0 flex-1 text-left",
            compact && "md:sr-only",
            avatarOnly && "sr-only",
          )}
        >
          <span className="block truncate text-body font-medium leading-5">
            {displayName}
          </span>{" "}
          <span className="block truncate text-caption leading-4 text-sidebar-muted">
            {user?.email ?? "Signed in"}
          </span>
        </span>
        <ChevronRight
          className={cn(
            ICON_SIZES.menu,
            "shrink-0 text-sidebar-muted",
            compact && "md:hidden",
            avatarOnly && "hidden",
          )}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      </button>

      {open && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={menuRef}
              id={menuId}
              role="menu"
              aria-label="Account"
              data-placement={placement}
              className="fixed z-[80] overflow-y-auto rounded-lg border border-border bg-surface p-1 text-foreground shadow-sm"
              style={{
                ...menuStyle,
                visibility: menuStyle ? "visible" : "hidden",
              }}
            >
              <div className="border-b border-border px-2.5 py-2">
                <p className="truncate text-body font-medium">{displayName}</p>
                {user?.email ? (
                  <p className="truncate text-caption text-muted-foreground">
                    {user.email}
                  </p>
                ) : null}
              </div>
              {groups.map((group) => {
                const grouped = items.filter((item) => item.group === group);
                if (grouped.length === 0) return null;
                return (
                  <div
                    key={group}
                    className="border-b border-border py-1 last:border-b-0"
                  >
                    {grouped.map((item) => {
                      if (item.kind === "appearance") {
                        const AppearanceIcon =
                          currentTheme === "dark"
                            ? ICONS.appearanceDark
                            : ICONS.appearanceLight;
                        return (
                          <div
                            key={item.id}
                            className="flex h-9 items-center gap-2.5 rounded-lg px-2.5"
                          >
                            <NavIcon icon={AppearanceIcon} size="menu" />
                            <span className="min-w-0 flex-1 truncate text-body">
                              {item.label}
                            </span>
                            <Switch
                              checked={currentTheme === "dark"}
                              label="Dark theme"
                              data-profile-menu-item="true"
                              onCheckedChange={(checked) =>
                                setTheme(checked ? "dark" : "light")
                              }
                            />
                          </div>
                        );
                      }
                      if (item.kind === "signout") {
                        return (
                          <MenuItem
                            key={item.id}
                            icon={ICONS[item.icon]}
                            label={
                              logout.isPending ? "Logging out…" : item.label
                            }
                            disabled={logout.isPending}
                            onClick={() => logout.mutate()}
                          />
                        );
                      }
                      return (
                        <MenuItem
                          key={item.id}
                          icon={ICONS[item.icon]}
                          label={item.label}
                          href={item.href}
                          onClick={() => setOpen(false)}
                        />
                      );
                    })}
                  </div>
                );
              })}
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}
