import { LogoMark } from "@/components/brand/logo-mark";
import { cn } from "@/lib/utils";

export type LogoSize = "sm" | "md" | "lg";

/**
 * Lockup sizes in px. The wordmark is artwork, not body copy, so its sizes sit
 * outside the type tokens (the layout probe skips `[data-brand-wordmark]`).
 */
const SIZES: Record<LogoSize, { mark: number; text: number; gap: number }> = {
  sm: { mark: 24, text: 18, gap: 8 },
  md: { mark: 32, text: 24, gap: 10 },
  lg: { mark: 88, text: 64, gap: 20 },
};

/**
 * Juris·AI lockup: mark + wordmark ("Juris" in text color, "·AI" in brass).
 * On light backgrounds use `md` or larger: brass-text "·AI" is ~3.5:1 there,
 * AA only as large text (bold >= 18.66px), so `sm`'s 18px fails axe.
 */
export function Logo({
  size = "sm",
  showMark = true,
  className,
}: {
  size?: LogoSize;
  /** `false` for the wordmark alone. */
  showMark?: boolean;
  className?: string;
}) {
  const { mark, text, gap } = SIZES[size];
  return (
    <span
      role="img"
      aria-label="Juris-AI"
      className={cn("inline-flex items-center", className)}
      style={{ gap }}
    >
      {showMark ? <LogoMark size={mark} decorative /> : null}
      <span
        aria-hidden="true"
        data-brand-wordmark=""
        className="whitespace-nowrap font-display font-bold leading-none text-brand-wordmark"
        style={{
          fontSize: text,
          letterSpacing: text <= 24 ? "-0.02em" : "-0.03em",
        }}
      >
        Juris<span className="text-brand-wordmark-accent">·AI</span>
      </span>
    </span>
  );
}
