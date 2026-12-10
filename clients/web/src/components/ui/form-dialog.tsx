"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";

/**
 * Modal dialog for small forms (rename, move). Uses `showModal()` like
 * ConfirmDialog, so the browser traps focus, Esc closes it, and the rest of
 * the page is inert while it is open.
 */
export function FormDialog({
  open,
  onOpenChange,
  title,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      className="m-auto w-[min(92vw,400px)] rounded-lg border border-border bg-surface p-5 text-foreground backdrop:bg-foreground/55"
      onCancel={() => onOpenChange(false)}
      onClose={() => {
        if (open) onOpenChange(false);
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onOpenChange(false);
      }}
    >
      {open ? (
        <>
          <h2 id={titleId} className="text-lg font-semibold">
            {title}
          </h2>
          {children}
        </>
      ) : null}
    </dialog>
  );
}
