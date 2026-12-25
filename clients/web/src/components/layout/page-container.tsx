import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * The left/right padding of every workspace page (the dashboard's): 16px,
 * 32px from `sm`. Full-bleed views (the conversation) put it on their own
 * content edges so text lines up with every other page, and mark those
 * elements `data-page-gutter` (the layout suite checks both).
 */
export const PAGE_GUTTER = "px-4 sm:px-8";

/** The content column of every workspace page. */
export const PAGE_MAX_WIDTH = "max-w-5xl";

/**
 * A workspace page's content box: the shared max-width, gutter and vertical
 * rhythm. By default it is also the page's one vertical scroller (`h-full`
 * inside the shell's `<main>`); pass `scroll={false}` where the layout
 * already scrolls (settings: its `<main>`).
 *
 * The scroller is `relative` so an absolutely positioned descendant (an
 * sr-only file input, say) is laid out inside it and can't stretch the
 * document past the `h-dvh` shell.
 */
export function PageContainer({
  children,
  className,
  scroll = true,
}: {
  children: ReactNode;
  className?: string;
  scroll?: boolean;
}) {
  const content = (
    <div
      data-page-container=""
      className={cn("mx-auto w-full py-8", PAGE_MAX_WIDTH, PAGE_GUTTER, className)}
    >
      {children}
    </div>
  );
  if (!scroll) return content;
  return <div className="relative h-full overflow-y-auto">{content}</div>;
}
