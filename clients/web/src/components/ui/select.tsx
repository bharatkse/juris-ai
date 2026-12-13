import * as React from "react";

import { cn } from "@/lib/utils";

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "size"> {
  /** `sm` for compact filter rows (Memory list); `md` matches Input. */
  size?: "sm" | "md";
}

/** Native select styled like Input: the one select style in the app. */
export const Select = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, size = "md", ...props }, ref) => (
    <select
      ref={ref}
      className={cn(
        "rounded-md border border-border bg-surface text-foreground outline-none transition-colors hover:border-muted-foreground focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/20 disabled:cursor-not-allowed disabled:opacity-60",
        size === "md" ? "h-10 px-3 text-body" : "h-9 px-2 text-caption",
        className,
      )}
      {...props}
    />
  ),
);
Select.displayName = "Select";
