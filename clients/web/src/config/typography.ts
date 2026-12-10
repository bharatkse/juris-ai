/**
 * Font-size utilities generated from `docs/design/tokens.json` (`type`) by
 * `tailwind.config.ts`: `text-hero`, `text-h1`, `text-body`, ...
 *
 * Listed here so `cn()` (tailwind-merge) knows they are sizes, not colours:
 * without that, `cn("text-body", "text-muted-foreground")` drops one of them.
 * `typography.test.ts` keeps this list equal to the token file.
 */
export const FONT_SIZE_TOKENS = [
  "hero",
  "hero-sm",
  "display-lg",
  "lead",
  "display",
  "h1",
  "h2",
  "body",
  "body-serif",
  "caption",
  "label",
] as const;

export type FontSizeToken = (typeof FONT_SIZE_TOKENS)[number];
