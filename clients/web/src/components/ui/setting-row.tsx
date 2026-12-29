import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function SettingRow({
  label,
  description,
  children,
  htmlFor,
  info,
}: {
  label: string;
  description?: string;
  children: ReactNode;
  htmlFor?: string;
  /** Inline after the label (an InfoTip). */
  info?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-3 border-b border-border py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between sm:gap-8">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1">
          {htmlFor ? (
            <label htmlFor={htmlFor} className="text-body font-medium text-foreground">
              {label}
            </label>
          ) : (
            <p className="text-body font-medium text-foreground">{label}</p>
          )}
          {info}
        </div>
        {description ? (
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
      <div className="flex shrink-0 items-center justify-start sm:w-56 sm:justify-end">
        {children}
      </div>
    </div>
  );
}

/**
 * A titled group of setting rows. `level={1}` marks the section whose title is
 * the page title (one per page); every other section is an `h2`.
 */
export function SettingsSection({
  title,
  description,
  children,
  className,
  level = 2,
  info,
}: {
  title: string;
  description?: string;
  children: ReactNode;
  className?: string;
  level?: 1 | 2;
  /** Inline after the title (an InfoTip). */
  info?: ReactNode;
}) {
  const Heading = level === 1 ? "h1" : "h2";
  return (
    <section className={cn("space-y-1", className)}>
      <div className="mb-4">
        <div className="flex items-center gap-1">
          <Heading
            className={cn("font-semibold", level === 1 ? "text-h1" : "text-h2")}
          >
            {title}
          </Heading>
          {info}
        </div>
        {description ? (
          <p className="mt-2 text-body leading-6 text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
      <div className="rounded-lg border border-border bg-surface px-4">
        {children}
      </div>
    </section>
  );
}
