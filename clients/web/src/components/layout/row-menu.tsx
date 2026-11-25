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
import { ICON_STROKE } from "@/config/navigation";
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
}: {
  label: string;
  actions: RowMenuAction[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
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
    <div className="relative w-7 shrink-0">
      <button
        ref={triggerRef}
        type="button"
        data-state={open ? "open" : "closed"}
        className={cn(
          "grid size-7 place-items-center rounded-lg text-sidebar-muted outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-ring",
          "opacity-100 [@media(hover:hover)_and_(pointer:fine)]:opacity-0",
          "[@media(hover:hover)_and_(pointer:fine)]:group-hover:opacity-100",
          "[@media(hover:hover)_and_(pointer:fine)]:focus-visible:opacity-100",
          "[@media(hover:hover)_and_(pointer:fine)]:data-[state=open]:opacity-100",
        )}
        aria-label={`Actions for ${label}`}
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
          className="size-4"
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      </button>
      {mounted && menu ? createPortal(menu, document.body) : null}
    </div>
  );
}
