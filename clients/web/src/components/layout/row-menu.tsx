"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Ellipsis } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { MenuItem } from "@/components/layout/menu-item";
import {
  placeRowMenu,
  ROW_MENU_WIDTH_PX,
} from "@/components/layout/row-menu-position";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { cn } from "@/lib/utils";

export interface RowMenuAction {
  label: string;
  icon: LucideIcon;
  onClick: () => void;
  danger?: boolean;
  disabled?: boolean;
}

export function RowMenu({
  label,
  actions,
  open,
  onOpenChange,
  variant = "row",
  triggerLabel,
}: {
  label: string;
  actions: RowMenuAction[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** `row`: hover-revealed sidebar trigger. `toolbar`: always-visible header trigger. */
  variant?: "row" | "toolbar";
  triggerLabel?: string;
}) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const [mounted, setMounted] = useState(false);
  const [sheet, setSheet] = useState(false);
  const [placed, setPlaced] = useState(false);
  const [coords, setCoords] = useState({
    top: 0,
    left: 0,
    maxHeight: 240,
  });

  useEffect(() => {
    setMounted(true);
  }, []);

  useLayoutEffect(() => {
    if (!open) {
      setPlaced(false);
      return;
    }
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const next = placeRowMenu({
      trigger: {
        top: rect.top,
        left: rect.left,
        right: rect.right,
        bottom: rect.bottom,
      },
      viewport: { width: window.innerWidth, height: window.innerHeight },
      menuHeight: menuRef.current?.scrollHeight ?? 200,
    });
    setSheet(next.sheet);
    setCoords({ top: next.top, left: next.left, maxHeight: next.maxHeight });
    setPlaced(true);
  }, [open, actions]);

  useEffect(() => {
    if (!open || !placed) return;
    menuRef.current
      ?.querySelector<HTMLElement>('[role="menuitem"]:not([disabled])')
      ?.focus();
  }, [open, placed]);

  useEffect(() => {
    if (!open) return;

    function onPointerDown(event: MouseEvent) {
      const target = event.target as Node;
      if (
        menuRef.current?.contains(target) ||
        triggerRef.current?.contains(target)
      ) {
        return;
      }
      onOpenChange(false);
    }

    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onOpenChange(false);
        triggerRef.current?.focus();
        return;
      }
      const items = Array.from(
        menuRef.current?.querySelectorAll<HTMLElement>(
          '[role="menuitem"]:not([disabled])',
        ) ?? [],
      );
      if (items.length === 0) return;
      const index = items.indexOf(document.activeElement as HTMLElement);
      const focusAt = (next: number) =>
        items[(next + items.length) % items.length]?.focus();
      if (event.key === "ArrowDown") {
        event.preventDefault();
        focusAt(index + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        focusAt(index < 0 ? -1 : index - 1);
      } else if (event.key === "Home") {
        event.preventDefault();
        focusAt(0);
      } else if (event.key === "End") {
        event.preventDefault();
        focusAt(-1);
      } else if (event.key === "Tab" && index >= 0) {
        onOpenChange(false);
      }
    }

    function onScrollOrResize(event: Event) {
      if (
        event.type === "scroll" &&
        menuRef.current?.contains(event.target as Node)
      ) {
        return;
      }
      onOpenChange(false);
    }

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onScrollOrResize);
    document.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onScrollOrResize);
      document.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open, onOpenChange]);

  const menu = open ? (
    <div
      ref={menuRef}
      id={menuId}
      role="menu"
      aria-label={`${label} actions`}
      data-state="open"
      className={cn(
        "z-[80] overflow-y-auto rounded-lg border border-border bg-surface p-1 shadow-sm",
        sheet
          ? "fixed inset-x-0 bottom-0 max-h-[min(50dvh,24rem)] rounded-b-none"
          : "fixed w-52",
      )}
      style={
        sheet
          ? {
              maxHeight: "min(50dvh, 24rem)",
              visibility: placed ? "visible" : "hidden",
            }
          : {
              top: coords.top,
              left: coords.left,
              maxHeight: coords.maxHeight,
              width: ROW_MENU_WIDTH_PX,
              visibility: placed ? "visible" : "hidden",
            }
      }
    >
      {actions.map((action) => (
        <MenuItem
          key={action.label}
          icon={action.icon}
          label={action.label}
          danger={action.danger}
          disabled={action.disabled}
          onClick={() => {
            action.onClick();
            onOpenChange(false);
          }}
        />
      ))}
    </div>
  ) : null;

  return (
    <div className={cn("relative shrink-0", variant === "row" ? "w-7" : "w-9")}>
      <button
        ref={triggerRef}
        type="button"
        data-state={open ? "open" : "closed"}
        className={cn(
          "grid place-items-center rounded-lg outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-ring",
          variant === "row"
            ? [
                "size-7 text-sidebar-muted",
                "opacity-100 [@media(hover:hover)_and_(pointer:fine)]:opacity-0",
                "[@media(hover:hover)_and_(pointer:fine)]:group-hover:opacity-100",
                "[@media(hover:hover)_and_(pointer:fine)]:focus-visible:opacity-100",
                "[@media(hover:hover)_and_(pointer:fine)]:data-[state=open]:opacity-100",
              ]
            : "size-9 text-muted-foreground hover:text-foreground",
        )}
        aria-label={triggerLabel ?? `Actions for ${label}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => onOpenChange(!open)}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onOpenChange(!open);
          }
        }}
      >
        <Ellipsis
          className={ICON_SIZES.menu}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      </button>
      {mounted && menu ? createPortal(menu, document.body) : null}
    </div>
  );
}
