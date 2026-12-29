"use client";

import { Info } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/button";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";

/**
 * A small info icon with a tooltip on hover and keyboard focus (Esc hides
 * it). The text is the button's description for screen readers. The tooltip
 * renders in a portal so cards with overflow clipping don't cut it off.
 */
export function InfoTip({ label, text }: { label: string; text: string }) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [at, setAt] = useState<{ top: number; left: number } | null>(null);

  function show() {
    const rect = trigger.current?.getBoundingClientRect();
    if (rect) setAt({ top: rect.bottom + 6, left: rect.left + rect.width / 2 });
  }
  const hide = () => setAt(null);

  useEffect(() => {
    if (!at) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") hide();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", hide, true);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", hide, true);
    };
  }, [at]);

  return (
    <>
      <Button
        ref={trigger}
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label={label}
        aria-describedby={id}
        onPointerEnter={show}
        onPointerLeave={hide}
        onFocus={show}
        onBlur={hide}
      >
        <Info
          className={ICON_SIZES.inline}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      </Button>
      <span id={id} hidden>
        {text}
      </span>
      {at && typeof document !== "undefined"
        ? createPortal(
            <span
              role="tooltip"
              className="pointer-events-none fixed z-[90] max-w-64 -translate-x-1/2 rounded-md border border-border bg-surface px-2 py-1 text-caption text-foreground shadow-sm"
              style={{ top: at.top, left: at.left }}
            >
              {text}
            </span>,
            document.body,
          )
        : null}
    </>
  );
}
