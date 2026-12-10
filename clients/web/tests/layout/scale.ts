import { readFileSync } from "node:fs";

import { ICON_SIZES, ICON_STROKE } from "../../src/config/navigation";

const tokens = JSON.parse(
  readFileSync(new URL("../../docs/design/tokens.json", import.meta.url), "utf8"),
) as { type: Record<string, { $value: { fontSize: string } }> };

/** Every font size in the type tokens, in px. */
export const FONT_SIZES = [
  ...new Set(Object.values(tokens.type).map((t) => Number.parseFloat(t.$value.fontSize))),
];

/** `ICON_SIZES` classes in px: `size-nav-icon` is 1.125rem, `size-N` is N × 4px. */
export const ICON_PX = [
  ...new Set(
    Object.values(ICON_SIZES).map((cls) =>
      cls === "size-nav-icon" ? 18 : Number.parseFloat(cls.slice("size-".length)) * 4,
    ),
  ),
];

export const STROKE = String(ICON_STROKE);
