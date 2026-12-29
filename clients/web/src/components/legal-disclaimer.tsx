import { ShieldCheck } from "lucide-react";

import { cn, LEGAL_DISCLAIMER } from "@/lib/utils";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";

export function LegalDisclaimer({
  className,
  inverse = false,
}: {
  className?: string;
  inverse?: boolean;
}) {
  return (
    <p
      className={cn(
        "flex items-start gap-2 text-caption leading-5",
        inverse ? "text-sidebar-foreground/60" : "text-muted-foreground",
        className,
      )}
    >
      <ShieldCheck
        className={cn(ICON_SIZES.chip, "mt-0.5 shrink-0 text-primary")}
        aria-hidden="true" strokeWidth={ICON_STROKE}
      />
      <span>{LEGAL_DISCLAIMER}</span>
    </p>
  );
}
