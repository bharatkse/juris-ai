"use client";

import { useEffect, useState, type ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import { ChevronDown, ChevronRight } from "lucide-react";

import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { cn } from "@/lib/utils";

const STORAGE_PREFIX = "juris-sidebar-section:";

function readOpen(storageKey: string, fallback: boolean): boolean {
  try {
    const value = globalThis.localStorage?.getItem(
      `${STORAGE_PREFIX}${storageKey}`,
    );
    return value == null ? fallback : value === "open";
  } catch {
    return fallback;
  }
}

export function SidebarSection({
  label,
  icon,
  collapsible,
  storageKey,
  action,
  children,
  className,
  fill = false,
}: {
  label: string;
  icon?: LucideIcon;
  collapsible: boolean;
  storageKey?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  fill?: boolean;
}) {
  const [open, setOpen] = useState(true);
  const Icon = icon;
  const id = `sidebar-section-${(storageKey ?? label).toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;

  useEffect(() => {
    if (!collapsible || !storageKey) return;
    setOpen(readOpen(storageKey, true));
  }, [collapsible, storageKey]);

  function toggle() {
    const next = !open;
    setOpen(next);
    if (storageKey) {
      try {
        globalThis.localStorage?.setItem(
          `${STORAGE_PREFIX}${storageKey}`,
          next ? "open" : "closed",
        );
      } catch {
        // Storage can be disabled; the section still works for this session.
      }
    }
  }

  return (
    <section
      className={cn(
        "px-2",
        fill ? "flex min-h-0 flex-1 flex-col" : "shrink-0",
        className,
      )}
      aria-label={label}
    >
      <div className="group flex h-9 shrink-0 items-center gap-2 rounded-lg pl-2.5 pr-1.5">
        {collapsible ? (
          <button
            type="button"
            className="flex h-full min-w-0 flex-1 items-center gap-2 text-left text-caption font-medium text-sidebar-muted outline-none hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-ring"
            aria-expanded={open}
            aria-controls={id}
            onClick={toggle}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toggle();
              }
            }}
          >
            {Icon ? (
              <Icon
                className={cn(ICON_SIZES.inline, "shrink-0")}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
            ) : null}
            <span className="min-w-0 flex-1 truncate">{label}</span>
            {open ? (
              <ChevronDown
                className={cn(ICON_SIZES.inline, "shrink-0")}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
            ) : (
              <ChevronRight
                className={cn(ICON_SIZES.inline, "shrink-0")}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
            )}
          </button>
        ) : (
          <p className="min-w-0 flex-1 truncate text-caption font-medium text-sidebar-muted">
            {label}
          </p>
        )}
        {action}
      </div>
      {collapsible ? (
        <div
          id={id}
          className={cn(
            "overflow-hidden transition-[grid-template-rows,height] duration-fast motion-reduce:transition-none",
            open ? "grid" : "h-0",
          )}
          style={{ gridTemplateRows: open ? "1fr" : "0fr" }}
          aria-hidden={!open}
          inert={!open ? true : undefined}
        >
          <div className="min-h-0 overflow-hidden">{children}</div>
        </div>
      ) : (
        <div
          id={id}
          className={cn(fill && "flex min-h-0 flex-1 flex-col")}
        >
          {children}
        </div>
      )}
    </section>
  );
}
