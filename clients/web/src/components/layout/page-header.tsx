import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * A page's one title: its `<h1>`, at the top of the content area. Pass the
 * name from `config/pages.ts` (or the record's own name on a detail page)
 * so the h1, the nav label and the document title can't drift apart.
 */
export function PageHeader({
  title,
  description,
  info,
  actions,
  above,
  className,
}: {
  title: string;
  description?: ReactNode;
  /** Inline after the title (an InfoTip). */
  info?: ReactNode;
  /** Right of the title block (wraps under it on a narrow screen). */
  actions?: ReactNode;
  /** Above the title: a back link to the parent page. */
  above?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-4",
        className,
      )}
    >
      <div className="min-w-0">
        {above}
        <div className="flex items-center gap-1">
          <h1 className="text-h1 font-semibold">{title}</h1>
          {info}
        </div>
        {description ? (
          <p className="mt-2 text-body leading-6 text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
      {actions}
    </div>
  );
}
