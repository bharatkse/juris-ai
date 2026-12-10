import * as React from "react";

import { cn } from "@/lib/utils";

export function Label({
  className,
  ...props
}: React.LabelHTMLAttributes<HTMLLabelElement>) {
  return (
    <label
      className={cn(
        "text-label font-semibold uppercase text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
