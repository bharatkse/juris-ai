import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import {
  BRAND_COLORS,
  BRAND_HSL,
  DEFAULT_THEME,
  generateThemeCss,
  parseThemeMode,
  THEME_BROWSER_COLORS,
  TOKEN_NAMES,
  lightTokens,
  palettes,
} from "@/config/theme";
import { contrastRatio, hslChannelsToRgb } from "@/features/theme/contrast";

describe("parseThemeMode", () => {
  it("defaults to light", () => {
    expect(parseThemeMode(undefined)).toBe("light");
    expect(parseThemeMode(null)).toBe("light");
    expect(parseThemeMode("")).toBe("light");
  });

  it("accepts only light and dark", () => {
    expect(parseThemeMode("light")).toBe("light");
    expect(parseThemeMode("dark")).toBe("dark");
  });

  it("falls back on invalid stored values", () => {
    expect(parseThemeMode("system")).toBe("light");
    expect(parseThemeMode("sepia")).toBe("light");
    expect(parseThemeMode("DARK")).toBe("light");
    expect(parseThemeMode("system", "dark")).toBe("dark");
  });
});

describe("default theme env", () => {
  it("is light or dark", () => {
    expect(["light", "dark"]).toContain(DEFAULT_THEME);
  });
});

describe("token palettes", () => {
  it("defines every semantic token for each named theme", () => {
    for (const [name, palette] of Object.entries(palettes)) {
      for (const token of TOKEN_NAMES) {
        expect(palette.tokens[token], `${name}.${token}`).toMatch(
          /^[\d.]+ [\d.]+% [\d.]+%$/u,
        );
      }
    }
  });

  it("keeps src/styles/theme.css in sync with generateThemeCss()", () => {
    const cssPath = fileURLToPath(
      new URL("../styles/theme.css", import.meta.url),
    );
    const file = readFileSync(cssPath, "utf8");
    const generated = generateThemeCss();
    expect(file).toContain(generated);
  });

  it("uses pure white for the light background", () => {
    expect(lightTokens.background).toBe("0 0% 100%");
    expect(hslChannelsToRgb(lightTokens.background)).toEqual([255, 255, 255]);
    expect(THEME_BROWSER_COLORS.light.toLowerCase()).toBe("#ffffff");
  });
});

describe("brand colors", () => {
  it("keeps the HSL channels equal to the brand hex values", () => {
    for (const [name, hex] of Object.entries(BRAND_COLORS)) {
      const rgb = [1, 3, 5].map((i) =>
        Number.parseInt(hex.slice(i, i + 2), 16),
      );
      expect(
        hslChannelsToRgb(BRAND_HSL[name as keyof typeof BRAND_COLORS]),
        name,
      ).toEqual(rgb);
    }
  });

  it("keeps the wordmark accent at AA (4.5:1) on page and sidebar in both themes", () => {
    for (const [name, { tokens }] of Object.entries(palettes)) {
      for (const bg of ["background", "sidebar"] as const) {
        expect(
          contrastRatio(tokens["brand-wordmark-accent"], tokens[bg]),
          `${name} on ${bg}`,
        ).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it("swaps the mark's tile and stroke between light and dark", () => {
    const { light, dark } = palettes;
    expect(light.tokens["brand-tile"]).toBe(BRAND_HSL.ink);
    expect(light.tokens["brand-stroke"]).toBe(BRAND_HSL.brass);
    expect(dark.tokens["brand-tile"]).toBe(BRAND_HSL.brass);
    expect(dark.tokens["brand-stroke"]).toBe(BRAND_HSL.ink);
    expect(dark.tokens["brand-node"]).toBe(BRAND_HSL.ink);
  });
});
