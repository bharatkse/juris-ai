"use client";

import Link from "next/link";
import { Check, LoaderCircle } from "lucide-react";

import { NavIcon } from "@/components/layout/nav-item";
import { RowMenu, type RowMenuAction } from "@/components/layout/row-menu";
import { ICONS, ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { cn } from "@/lib/utils";

export function ConversationRow({
  href,
  title,
  active,
  onClick,
  menuOpen,
  onMenuOpenChange,
  actions,
  status,
}: {
  href: string;
  title: string;
  active: boolean;
  onClick: () => void;
  menuOpen: boolean;
  onMenuOpenChange: (open: boolean) => void;
  actions: RowMenuAction[];
  status?: "running" | "done" | "approval";
}) {
  return (
    <div
      data-state={menuOpen ? "open" : "closed"}
      className={cn(
        "group relative flex h-10 min-w-0 items-center rounded-lg md:h-9",
        active || menuOpen
          ? "bg-sidebar-active text-sidebar-foreground"
          : "text-sidebar-muted hover:bg-hover hover:text-sidebar-foreground",
      )}
    >
      <Link
        href={href}
        onClick={onClick}
        aria-current={active ? "page" : undefined}
        title={title}
        className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2.5 outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <NavIcon icon={ICONS.conversation} size="menu" />
        <span className="min-w-0 flex-1 truncate text-left text-body">
          {title}
        </span>
        {status ? (
          <span
            className={cn(
              "shrink-0",
              status === "done" && "text-success",
              status === "approval" && "text-warning",
            )}
            aria-label={
              status === "running"
                ? "Running"
                : status === "done"
                  ? "Complete"
                  : "Approval needed"
            }
          >
            {status === "done" ? (
              <Check className={ICON_SIZES.chip} strokeWidth={ICON_STROKE} />
            ) : status === "approval" ? (
              <span className="block size-1.5 rounded-full bg-warning" />
            ) : (
              <LoaderCircle
                className={cn(ICON_SIZES.chip, "animate-spin motion-reduce:animate-none")}
                strokeWidth={ICON_STROKE}
              />
            )}
          </span>
        ) : null}
      </Link>
      <RowMenu
        label={title}
        actions={actions}
        open={menuOpen}
        onOpenChange={onMenuOpenChange}
      />
    </div>
  );
}
