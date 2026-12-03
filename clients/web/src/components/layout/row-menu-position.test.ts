import { describe, expect, it } from "vitest";

import { placeRowMenu } from "@/components/layout/row-menu-position";

const viewport = { width: 1280, height: 800 };
const trigger = { top: 120, left: 220, right: 248, bottom: 148 };

describe("placeRowMenu", () => {
  it("opens to the right of the trigger, aligned to its top", () => {
    const placed = placeRowMenu({
      trigger,
      viewport,
      menuHeight: 160,
    });
    expect(placed.sheet).toBe(false);
    expect(placed.left).toBe(trigger.right + 6);
    expect(placed.top).toBe(trigger.top);
  });

  it("shifts up when the row is near the bottom of a short viewport", () => {
    const placed = placeRowMenu({
      trigger: { top: 540, left: 220, right: 248, bottom: 568 },
      viewport: { width: 1280, height: 600 },
      menuHeight: 180,
    });
    expect(placed.sheet).toBe(false);
    expect(placed.top + 180).toBeLessThanOrEqual(600 - 8);
    expect(placed.top).toBeGreaterThanOrEqual(8);
    expect(placed.left).toBe(248 + 6);
  });

  it("keeps a middle row on screen", () => {
    const placed = placeRowMenu({
      trigger: { top: 280, left: 220, right: 248, bottom: 308 },
      viewport: { width: 1280, height: 600 },
      menuHeight: 200,
    });
    expect(placed.top).toBeGreaterThanOrEqual(8);
    expect(placed.top + Math.min(200, placed.maxHeight)).toBeLessThanOrEqual(
      600 - 8,
    );
  });

  it("uses a sheet on a narrow viewport when neither side fits", () => {
    const placed = placeRowMenu({
      trigger: { top: 200, left: 220, right: 248, bottom: 228 },
      viewport: { width: 390, height: 800 },
      menuHeight: 180,
    });
    expect(placed.sheet).toBe(true);
  });
});
