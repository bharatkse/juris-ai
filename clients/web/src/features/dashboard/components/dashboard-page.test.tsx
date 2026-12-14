// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Conversation } from "@/types/api";

type QueryState = Record<string, unknown>;
const state = vi.hoisted(() => ({
  conversations: {} as QueryState,
  matters: {} as QueryState,
}));

vi.mock("@/features/conversations/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/conversations/queries")>()),
  useConversations: () => state.conversations,
}));
vi.mock("@/features/matters/queries", () => ({
  useMatters: () => state.matters,
  useMatterPersistence: () => "local",
}));
vi.mock("@/features/titles/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/titles/queries")>()),
  useConversationTitles: () => ({ data: {} }),
}));

import { DashboardPage } from "./dashboard-page";
import { COPY } from "@/constants/copy";

const conv = (id: string, title: string, updated_at: string): Conversation => ({
  id,
  title,
  user_id: "u1",
  is_active: true,
  memory_disabled: false,
  created_at: updated_at,
  updated_at,
});
const pageOf = (items: Conversation[]) => ({
  pages: [
    { items, pagination: { offset: 0, limit: 20, total: items.length, has_more: false } },
  ],
  pageParams: [0],
});
const section = (name: string) => screen.getByRole("region", { name });

afterEach(cleanup);

describe("DashboardPage", () => {
  it("renders one h1 and three labelled sections", () => {
    state.conversations = { isPending: true };
    state.matters = { isPending: true };
    render(<DashboardPage />);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    for (const name of ["Recent conversations", "Matters", "Recent activity"]) {
      expect(within(section(name)).getByLabelText(/^Loading/)).toBeInTheDocument();
    }
  });

  it("lists conversations newest first and links each", () => {
    const now = new Date().toISOString();
    const earlier = new Date(Date.now() - 3_600_000).toISOString();
    state.conversations = {
      isPending: false,
      isError: false,
      data: pageOf([conv("a", "Older chat", earlier), conv("b", "Newer chat", now)]),
    };
    state.matters = {
      isPending: false,
      isError: false,
      data: [
        {
          id: "p1",
          name: "Service law",
          description: "",
          instructions: "",
          conversation_ids: ["a"],
          document_ids: [],
          created_at: now,
          updated_at: now,
        },
      ],
    };
    render(<DashboardPage />);
    const links = within(section("Recent conversations"))
      .getAllByRole("listitem")
      .map((item) => within(item).getByRole("link"));
    expect(links.map((link) => link.textContent)).toEqual([
      expect.stringContaining("Newer chat"),
      expect.stringContaining("Older chat"),
    ]);
    expect(links[0]).toHaveAttribute("href", "/app/c/b");
    expect(within(section("Matters")).queryByText("Saved on this device")).toBeNull();
    expect(
      within(section("Matters")).getByRole("button", { name: "Where matters are stored" }),
    ).toHaveAccessibleDescription(COPY.matterStorage);
    expect(within(section("Matters")).getByRole("link", { name: /Service law/ })).toHaveAttribute(
      "href",
      "/matters/p1",
    );
    expect(within(section("Recent activity")).getByText("2 chats")).toBeInTheDocument();
  });

  it("shows empty states", () => {
    state.conversations = { isPending: false, isError: false, data: pageOf([]) };
    state.matters = { isPending: false, isError: false, data: [] };
    render(<DashboardPage />);
    expect(screen.getByText("No conversations yet")).toBeInTheDocument();
    expect(screen.getByText("No matters yet")).toBeInTheDocument();
    expect(screen.getByText("No activity this week")).toBeInTheDocument();
  });

  it("shows error states with retry", () => {
    const refetch = vi.fn();
    state.conversations = { isPending: false, isError: true, refetch };
    state.matters = { isPending: false, isError: true, refetch };
    render(<DashboardPage />);
    expect(screen.getAllByRole("alert")).toHaveLength(3);
    within(section("Matters")).getByRole("button", { name: "Retry" }).click();
    expect(refetch).toHaveBeenCalled();
  });
});
