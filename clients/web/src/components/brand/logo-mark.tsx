import { cn } from "@/lib/utils";

/** At or below this size the compact mark (thicker strokes, no hangers) reads better. */
const COMPACT_MAX_PX = 32;

export type LogoMarkVariant = "full" | "compact";

/**
 * The Juris·AI mark: scales drawn as an agent graph. Inline SVG so its colors
 * follow the theme (`--brand-tile`, `--brand-stroke`, `--brand-node`).
 */
export function LogoMark({
  size = 32,
  variant,
  decorative = false,
  className,
}: {
  size?: number;
  /** Defaults to `compact` at 32px and below, `full` above. */
  variant?: LogoMarkVariant;
  /** Hide from assistive tech when a label sits next to it. */
  decorative?: boolean;
  className?: string;
}) {
  const compact =
    (variant ?? (size <= COMPACT_MAX_PX ? "compact" : "full")) === "compact";
  const a11y = decorative
    ? ({ "aria-hidden": true } as const)
    : ({ role: "img", "aria-label": "Juris-AI" } as const);

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      width={size}
      height={size}
      className={cn("shrink-0", className)}
      data-brand-mark=""
      data-variant={compact ? "compact" : "full"}
      focusable="false"
      {...a11y}
    >
      <rect width="64" height="64" rx="15" className="fill-brand-tile" />
      <g
        className="stroke-brand-stroke"
        strokeLinecap="round"
        style={{ strokeWidth: compact ? 4 : 3.5 }}
      >
        <line x1="32" y1="18" x2="32" y2="47" />
        <line x1="23" y1="47" x2="41" y2="47" />
        <line x1="15" y1="23" x2="49" y2="23" />
      </g>
      {compact ? (
        <g className="fill-brand-node">
          <circle cx="15" cy="35" r="6" />
          <circle cx="49" cy="35" r="6" />
          <circle cx="32" cy="14" r="5" />
        </g>
      ) : (
        <>
          <g
            className="stroke-brand-stroke"
            strokeLinecap="round"
            style={{ strokeWidth: 2.5 }}
          >
            <line x1="15" y1="23" x2="15" y2="31" />
            <line x1="49" y1="23" x2="49" y2="31" />
          </g>
          <g
            fill="none"
            className="stroke-brand-node"
            style={{ strokeWidth: 3 }}
          >
            <circle cx="15" cy="36" r="5.5" />
            <circle cx="49" cy="36" r="5.5" />
          </g>
          <circle cx="32" cy="14" r="4.5" className="fill-brand-node" />
        </>
      )}
    </svg>
  );
}
