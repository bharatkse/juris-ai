"use client";

import Link from "next/link";
import { useState } from "react";

import { NavIcon } from "@/components/layout/nav-item";
import { RowMenu, type RowMenuAction } from "@/components/layout/row-menu";
import { ICONS } from "@/config/navigation";
import type { Project } from "@/features/projects/types";
import { cn } from "@/lib/utils";

export function ProjectRow({
  project,
  active,
  pinned = false,
  onClick,
  onPin,
  onRename,
  onDelete,
  actions,
}: {
  project: Pick<Project, "id" | "name">;
  active: boolean;
  pinned?: boolean;
  onClick: () => void;
  onPin?: () => void;
  onRename?: () => void;
  onDelete?: () => void;
  actions?: RowMenuAction[];
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuActions =
    actions ??
    [
      onPin
        ? {
            icon: pinned ? ICONS.unpin : ICONS.pinned,
            label: pinned ? "Unpin" : "Pin",
            onClick: onPin,
          }
        : null,
      onRename
        ? {
            icon: ICONS.rename,
            label: "Rename",
            onClick: onRename,
          }
        : null,
      onDelete
        ? {
            icon: ICONS.delete,
            label: "Delete",
            danger: true,
            onClick: onDelete,
          }
        : null,
    ].filter((action): action is RowMenuAction => action != null);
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
        href={`/projects/${project.id}`}
        onClick={onClick}
        className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2.5 text-body outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-current={active ? "page" : undefined}
        title={project.name}
      >
        <NavIcon icon={ICONS.projects} size="nav" />
        <span className="min-w-0 flex-1 truncate text-left">{project.name}</span>
      </Link>
      <RowMenu
        label={project.name}
        open={menuOpen}
        onOpenChange={setMenuOpen}
        actions={menuActions}
      />
    </div>
  );
}
