import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { NavIcon } from "@/components/layout/nav-item";
import { cn } from "@/lib/utils";

/** The one empty state: icon, title, a line of body, optional action. */
export function EmptyState({
  icon,
  title,
  body,
  action,
  className,
}: {
  icon: LucideIcon;
  title: string;
  body: string;
  /** Usually an outline, small Button or Link styled with buttonVariants. */
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col items-center px-4 py-8 text-center",
        className,
      )}
    >
      <span className="text-muted-foreground">
        <NavIcon icon={icon} size="empty" />
      </span>
      <p className="mt-3 text-body font-medium">{title}</p>
      <p className="mt-1 text-body text-muted-foreground">{body}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}
