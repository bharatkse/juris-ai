"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * The one modal shell. A native `<dialog>` opened with `showModal()`, so the
 * browser traps focus, makes the page behind it inert, and fires `cancel` on
 * Esc. Every dialog: labelled by its title, capped to the viewport with
 * internal scroll, and a full-height sheet below the `sm` breakpoint.
 */
export const MODAL_CLASS = cn(
  "m-auto max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-lg border border-border bg-surface p-0 text-foreground shadow-sm backdrop:bg-foreground/55",
  "max-sm:m-0 max-sm:h-dvh max-sm:max-h-dvh max-sm:w-full max-sm:max-w-full max-sm:rounded-none max-sm:border-0",
);

export function Modal({
  open,
  onOpenChange,
  title,
  titleHidden = false,
  describedBy,
  dismissible = true,
  align = "center",
  className,
  bodyClassName = "p-5",
  header,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** Keep the title for `aria-labelledby` but hide it visually. */
  titleHidden?: boolean;
  describedBy?: string;
  /** False while an action runs: Esc and backdrop clicks are ignored. */
  dismissible?: boolean;
  /** `top`: anchored near the top on sm+ (command palette). */
  align?: "center" | "top";
  /** Width classes, e.g. `w-[min(92vw,400px)]`. */
  className?: string;
  bodyClassName?: string;
  /** Replaces the default title row (the title id is passed in). */
  header?: (titleId: string) => ReactNode;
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

  useEffect(() => {
    const dialog = ref.current;
    return () => {
      if (dialog?.open) dialog.close();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      aria-describedby={describedBy}
      className={cn(
        MODAL_CLASS,
        "w-[min(92vw,400px)]",
        align === "top" && "sm:mb-auto sm:mt-[15vh]",
        className,
      )}
      onCancel={(event) => {
        event.preventDefault();
        if (dismissible) onOpenChange(false);
      }}
      onClose={() => {
        if (open) onOpenChange(false);
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget && dismissible) {
          onOpenChange(false);
        }
      }}
    >
      {open ? (
        <div className={cn("min-h-full", bodyClassName)}>
          {header ? (
            header(titleId)
          ) : (
            <h2
              id={titleId}
              className={cn("text-h2 font-semibold", titleHidden && "sr-only")}
            >
              {title}
            </h2>
          )}
          {children}
        </div>
      ) : null}
    </dialog>
  );
}
