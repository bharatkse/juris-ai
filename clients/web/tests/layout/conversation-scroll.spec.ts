import type { Page } from "@playwright/test";

import { messages } from "./data";
import { expect, layoutDataset, settle, test } from "./fixtures";

/**
 * The conversation page has exactly one vertical scroll area, the message
 * list: the header and the composer stay put and the document never
 * scrolls, with a conversation far taller than the window.
 */
const longConversation = Array.from({ length: 30 }, (_, turn) =>
  messages.map((message) => ({ ...message, id: `${message.id}-${turn}` })),
).flat();

test.use({ dataset: { ...layoutDataset, messages: { t1: longConversation } } });

test.beforeEach(async ({ signIn }, info) => {
  test.skip(info.project.name !== "1440-light", "sizes set per test: runs once");
  await signIn();
});

function scrollState(page: Page) {
  return page.evaluate(() => {
    const scrollers = [...document.querySelectorAll<HTMLElement>("body *")]
      // A closed mobile drawer is inert and off screen: its list isn't the page's.
      .filter((el) => !el.closest("[inert]"))
      .filter((el) => {
        const { overflowY } = getComputedStyle(el);
        return (overflowY === "auto" || overflowY === "scroll") && el.scrollHeight > el.clientHeight + 1;
      })
      .map((el) => el.getAttribute("role") ?? el.tagName);
    const { documentElement: html, body } = document;
    const header = document.querySelector("main h1")!.getBoundingClientRect();
    const composer = document.querySelector("main form")!.getBoundingClientRect();
    const log = document.querySelector<HTMLElement>('[role="log"]')!;
    return {
      scrollers,
      html: { scrollHeight: html.scrollHeight, clientHeight: html.clientHeight },
      body: { scrollHeight: body.scrollHeight, clientHeight: body.clientHeight },
      scrollY: window.scrollY,
      headerTop: header.top,
      composerBottom: composer.bottom,
      viewport: window.innerHeight,
      fromBottom: log.scrollHeight - log.scrollTop - log.clientHeight,
    };
  });
}

for (const size of [
  { width: 375, height: 667 },
  { width: 1280, height: 800 },
]) {
  test(`one scroll area, no document scroll at ${size.width}px`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.goto("/app/c/t1");
    await settle(page);
    const state = await scrollState(page);
    expect(state.scrollers, "vertical scrollers").toEqual(["log"]);
    expect(state.html.scrollHeight, "html scrolls").toBeLessThanOrEqual(state.html.clientHeight);
    expect(state.body.scrollHeight, "body scrolls").toBeLessThanOrEqual(state.body.clientHeight);
    expect(state.headerTop, "header in view").toBeGreaterThanOrEqual(0);
    expect(state.composerBottom, "composer in view").toBeLessThanOrEqual(state.viewport);
    expect(state.fromBottom, "opens at the latest message").toBeLessThanOrEqual(2);

    // Wheel over the header, and a script scroll: the page itself never moves.
    await page.getByRole("heading", { level: 1 }).hover();
    await page.mouse.wheel(0, 600);
    await page.evaluate(() => window.scrollTo(0, 500));
    const after = await scrollState(page);
    expect(after.scrollY, "window scrollY").toBe(0);
    expect(after.headerTop).toBe(state.headerTop);
    expect(after.composerBottom).toBe(state.composerBottom);
  });
}

test("scrolling up in the list holds its place; the header and composer stay", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/app/c/t1");
  await settle(page);
  const log = page.getByRole("log", { name: "Conversation messages" });
  await log.hover();
  await page.mouse.wheel(0, -1500);
  await expect(page.getByRole("button", { name: "Scroll to bottom" })).toBeVisible();
  const state = await scrollState(page);
  expect(state.fromBottom).toBeGreaterThan(1000);
  expect(state.headerTop).toBeGreaterThanOrEqual(0);
  expect(state.composerBottom).toBeLessThanOrEqual(state.viewport);
  await page.getByRole("button", { name: "Scroll to bottom" }).click();
  await expect.poll(async () => (await scrollState(page)).fromBottom).toBeLessThanOrEqual(2);
});

test("an on-screen keyboard that only shrinks the visual viewport keeps the composer above it", async ({
  page,
}) => {
  // iOS Safari: the keyboard shrinks window.visualViewport, not the layout.
  await page.addInitScript(() => {
    const fake = new EventTarget() as EventTarget & { height: number; scale: number };
    fake.height = window.innerHeight;
    fake.scale = 1;
    Object.defineProperty(window, "visualViewport", { configurable: true, value: fake });
    (window as unknown as { __viewport: typeof fake }).__viewport = fake;
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/app/c/t1");
  await settle(page);
  await page.getByRole("textbox").first().focus();
  await page.evaluate(() => {
    const fake = (window as unknown as { __viewport: EventTarget & { height: number } }).__viewport;
    fake.height = 500;
    fake.dispatchEvent(new Event("resize"));
  });
  await expect
    .poll(async () => (await scrollState(page)).composerBottom, "composer above the keyboard")
    .toBeLessThanOrEqual(500);
  const open = await scrollState(page);
  expect(open.headerTop, "header still in view").toBeGreaterThanOrEqual(0);
  expect(open.scrollers).toEqual(["log"]);

  await page.evaluate(() => {
    const fake = (window as unknown as { __viewport: EventTarget & { height: number } }).__viewport;
    fake.height = window.innerHeight;
    fake.dispatchEvent(new Event("resize"));
  });
  await expect.poll(async () => (await scrollState(page)).composerBottom).toBeGreaterThan(800);
});
