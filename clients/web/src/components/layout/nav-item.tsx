"use client";

import Link from "next/link";
import type { LucideIcon } from "lucide-react";
import { LoaderCircle } from "lucide-react";

import { ICON_SIZES, ICON_STROKE, type IconRole } from "@/config/navigation";
import { cn } from "@/lib/utils";

export const NAV_ICON_SLOT =
  "nav-icon-slot grid size-5 shrink-0 place-items-center";
export const NAV_LABEL_CLASS = "nav-item-label min-w-0 flex-1 truncate text-left";

export function NavIcon({
  icon: Icon,
  size = "nav",
}: {
  icon: LucideIcon;
  size?: IconRole;
}) {
  return (
    <span className={NAV_ICON_SLOT} aria-hidden="true">
      <Icon
        className={ICON_SIZES[size]}
        strokeWidth={ICON_STROKE}
      />
    </span>
  );
}

export function GroupHeader({
  children,
  collapsed = false,
}: {
  children: string;
  collapsed?: boolean;
}) {
  if (collapsed) {
    return (
      <div
        className="mx-2 my-1 hidden h-px bg-sidebar-border md:block"
        role="separator"
        aria-hidden="true"
      />
    );
  }
  return (
    <p className="flex h-9 items-center pr-2.5 pl-10 text-caption font-medium text-sidebar-muted">
      {children}
    </p>
  );
}

/** Row layout shared by every sidebar action row (and the logo row). */
export const navRowClass = (active: boolean, collapsed: boolean) =>
  cn(
    "group/nav relative flex h-10 w-full min-w-0 items-center gap-2.5 rounded-lg px-2.5 text-body outline-none transition-colors duration-fast md:h-9",
    "focus-visible:ring-2 focus-visible:ring-ring",
    collapsed && "md:size-10 md:justify-center md:px-0",
    active
      ? "bg-sidebar-active font-medium text-sidebar-foreground"
      : "font-normal text-sidebar-muted hover:bg-hover hover:text-sidebar-foreground",
  );

export function NavItem({
  icon,
  label,
  href,
  active = false,
  badge,
  collapsed = false,
  onClick,
  loading = false,
  navId,
}: {
  icon: LucideIcon;
  label: string;
  href?: string;
  active?: boolean;
  badge?: string | number;
  collapsed?: boolean;
  onClick?: () => void;
  loading?: boolean;
  navId?: string;
}) {
  const classes = navRowClass(active, collapsed);

  const body = (
    <>
      {loading ? (
        <span className={NAV_ICON_SLOT} aria-hidden="true">
          <LoaderCircle
            className={cn(ICON_SIZES.inline, "animate-spin")}
            strokeWidth={ICON_STROKE}
          />
        </span>
      ) : (
        <NavIcon icon={icon} size="nav" />
      )}
      <span className={cn(NAV_LABEL_CLASS, collapsed && "md:hidden")}>
        {label}
      </span>
      {badge != null && !collapsed ? (
        <span className="shrink-0 text-caption text-sidebar-muted">{badge}</span>
      ) : null}
    </>
  );

  if (href) {
    return (
      <Link
        href={href}
        data-nav-id={navId}
        aria-current={active ? "page" : undefined}
        aria-label={label}
        data-rail-tip={collapsed ? label : undefined}
        className={classes}
        onClick={onClick}
      >
        {body}
      </Link>
    );
  }

  return (
    <button
      type="button"
      data-nav-id={navId}
      aria-label={label}
      data-rail-tip={collapsed ? label : undefined}
      className={classes}
      disabled={loading}
      onClick={onClick}
    >
      {body}
    </button>
  );
}
