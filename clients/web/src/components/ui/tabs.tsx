"use client";

import Link from "next/link";
import {
  useRef,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from "react";

import { cn } from "@/lib/utils";

export interface TabItem {
  id: string;
  label: string;
  /** Where the tab lives: a route or a `?tab=` URL, so the URL is the selected tab. */
  href: string;
}

const tabId = (base: string, id: string) => `${base}-tab-${id}`;
const panelId = (base: string, id: string) => `${base}-panel-${id}`;

/**
 * WAI-ARIA tabs whose tabs are links (the URL holds the tab, so deep links,
 * Back and a new browser tab all work). Manual activation: ←/→, Home and End
 * move focus along the tabs; Enter, Space or a click opens one. Only the
 * selected tab is in the Tab order. `onActivate` may cancel a switch with
 * `event.preventDefault()` (unsaved changes).
 */
export function TabList({
  items,
  selectedId,
  label,
  idBase,
  onActivate,
  className,
}: {
  items: readonly TabItem[];
  selectedId: string;
  /** The tablist's accessible name. */
  label: string;
  /** Prefix for the tab and panel ids (pair with TabPanel's). */
  idBase: string;
  onActivate?: (item: TabItem, event: MouseEvent<HTMLAnchorElement>) => void;
  className?: string;
}) {
  const refs = useRef<Array<HTMLAnchorElement | null>>([]);

  function onKeyDown(event: KeyboardEvent<HTMLAnchorElement>, index: number) {
    const last = items.length - 1;
    const next =
      event.key === "ArrowRight"
        ? index === last
          ? 0
          : index + 1
        : event.key === "ArrowLeft"
          ? index === 0
            ? last
            : index - 1
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? last
              : null;
    if (next !== null) {
      event.preventDefault();
      refs.current[next]?.focus();
      return;
    }
    // A link opens on Enter only; tabs open on Space too.
    if (event.key === " ") {
      event.preventDefault();
      event.currentTarget.click();
    }
  }

  return (
    <div
      role="tablist"
      aria-label={label}
      aria-orientation="horizontal"
      className={cn(
        "flex gap-1 overflow-x-auto border-b border-border",
        className,
      )}
    >
      {items.map((item, index) => {
        const selected = item.id === selectedId;
        return (
          <Link
            key={item.id}
            ref={(element) => {
              refs.current[index] = element;
            }}
            href={item.href}
            role="tab"
            id={tabId(idBase, item.id)}
            aria-selected={selected}
            aria-controls={selected ? panelId(idBase, item.id) : undefined}
            tabIndex={selected ? 0 : -1}
            scroll={false}
            onClick={(event) => {
              if (selected) {
                event.preventDefault();
                return;
              }
              onActivate?.(item, event);
            }}
            onKeyDown={(event) => onKeyDown(event, index)}
            className={cn(
              "relative -mb-px inline-flex h-10 shrink-0 items-center rounded-t-md border-b-2 px-3 text-body outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              selected
                ? "border-primary font-medium text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {item.label}
          </Link>
        );
      })}
    </div>
  );
}

/** The selected tab's content. */
export function TabPanel({
  idBase,
  selectedId,
  children,
  className,
}: {
  idBase: string;
  selectedId: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role="tabpanel"
      id={panelId(idBase, selectedId)}
      aria-labelledby={tabId(idBase, selectedId)}
      tabIndex={0}
      className={cn(
        "rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-4 focus-visible:ring-offset-background",
        className,
      )}
    >
      {children}
    </div>
  );
}
