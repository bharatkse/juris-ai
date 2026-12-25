import AxeBuilder from "@axe-core/playwright";

import { expect, settle, test } from "./fixtures";
import { measureLayout, verticalScrollers } from "./probe";
import { ROUTES } from "./routes";
import { FONT_SIZES, ICON_PX, STROKE } from "./scale";

const ERROR_TEXT =
  /something went wrong|page not found|this page could not be found|failed to load|^not found$/iu;

for (const route of ROUTES) {
  test(`${route.name} (${route.path}) lays out cleanly`, async ({ page, signIn }) => {
    if (!route.public) await signIn();
    const response = await page.goto(route.path);
    expect(response?.status(), "deep link status").toBeLessThan(400);
    await settle(page);

    const m = await page.evaluate(measureLayout, {
      fontSizes: FONT_SIZES,
      iconSizes: ICON_PX,
      stroke: STROKE,
    });

    expect.soft(m.documentOverflow, "document horizontal overflow").toBeLessThanOrEqual(0);
    for (const aside of m.sidebarOverflow) {
      expect.soft(aside.overflow, `${aside.label} horizontal overflow`).toBeLessThanOrEqual(0);
    }
    expect.soft(m.h1, "exactly one h1").toHaveLength(1);
    expect.soft(m.h1.filter((text) => ERROR_TEXT.test(text)), "error page").toEqual([]);
    expect.soft(m.offScaleFonts, "font sizes outside the type tokens").toEqual([]);
    expect.soft(m.offScaleIcons, "icon sizes outside ICON_SIZES").toEqual([]);
    expect.soft(m.wrongStrokes, "icon strokes other than ICON_STROKE").toEqual([]);

    if (route.path.startsWith("/settings")) {
      // One vertical scroller: the settings content area (<main>), never
      // the document as well. An absolutely positioned element with no
      // positioned ancestor (an sr-only table header, say) used to stretch
      // the document past the h-dvh layout: two scrollbars on Usage. A long
      // data table may scroll in its own box (data-scroll-table).
      const scrollers = (await page.evaluate(verticalScrollers)).filter(
        (name) => name !== "DIV.max-h-96" && name !== "DIV.relative",
      );
      expect.soft(scrollers, "vertically scrollable elements").toEqual(
        scrollers.length === 0 ? [] : ["MAIN#main-content"],
      );
    }

    const axe = await new AxeBuilder({ page }).analyze();
    const serious = axe.violations
      .filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`);
    expect.soft(serious, "axe serious/critical violations").toEqual([]);
  });
}
