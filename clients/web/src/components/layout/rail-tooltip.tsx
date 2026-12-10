"use client";

import {
  useCallback,
  useEffect,
  useState,
  type FocusEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

/**
 * Tooltips for the collapsed rail. The sidebar clips its overflow (so the
 * 56px rail never scrolls sideways), which would also clip tooltips placed
 * with `left-full`; these render in a portal with fixed coordinates instead.
 *
 * Mark a trigger with `data-rail-tip="Label"`; spread `handlers` on the rail.
 */
export function useRailTooltip(enabled: boolean): {
  handlers: {
    onPointerOver: (event: PointerEvent<HTMLElement>) => void;
    onPointerLeave: () => void;
    onFocus: (event: FocusEvent<HTMLElement>) => void;
    onBlur: () => void;
  };
  tooltip: ReactNode;
} {
  const [tip, setTip] = useState<{
    label: string;
    top: number;
    left: number;
  } | null>(null);

  const show = useCallback(
    (target: EventTarget | null) => {
      if (!enabled || !(target instanceof Element)) return;
      const trigger = target.closest<HTMLElement>("[data-rail-tip]");
      const label = trigger?.dataset.railTip;
      if (!trigger || !label) {
        setTip(null);
        return;
      }
      const rect = trigger.getBoundingClientRect();
      setTip({ label, top: rect.top + rect.height / 2, left: rect.right + 8 });
    },
    [enabled],
  );
  const hide = useCallback(() => setTip(null), []);

  useEffect(() => {
    if (!enabled) setTip(null);
  }, [enabled]);

  useEffect(() => {
    if (!tip) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setTip(null);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", hide, true);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", hide, true);
    };
  }, [tip, hide]);

  const tooltip =
    tip && typeof document !== "undefined"
      ? createPortal(
          <span
            role="tooltip"
            className="pointer-events-none fixed z-[90] -translate-y-1/2 whitespace-nowrap rounded-md border border-border bg-surface px-2 py-1 text-caption text-foreground shadow-sm"
            style={{ top: tip.top, left: tip.left }}
          >
            {tip.label}
          </span>,
          document.body,
        )
      : null;

  return {
    handlers: {
      onPointerOver: (event) => show(event.target),
      onPointerLeave: hide,
      onFocus: (event) => show(event.target),
      onBlur: hide,
    },
    tooltip,
  };
}
