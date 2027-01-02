// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { IntegrationsPage } from "@/features/integrations/components/integrations-page";
import type { IntegrationStatus } from "@/types/api";

const CONNECTED: IntegrationStatus = {
  integration: "gmail",
  available: true,
  connection: {
    active: true,
    address: "asha@example.org",
    connected_at: "2027-01-01T10:00:00Z",
  },
};

let status: Omit<IntegrationStatus, "integration"> | number;
// What the API lists next to Gmail.
let others: IntegrationStatus[];
let revoked: boolean;
let requests: string[];

beforeEach(() => {
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  revoked = true;
  requests = [];
  others = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      requests.push(`${method} ${input}`);
      if (method === "DELETE") {
        status = { available: true };
        return Response.json({ success: true, data: { revoked } });
      }
      if (typeof status === "number") {
        return Response.json(
          { success: false, error: { code: "X", message: "no" } },
          { status },
        );
      }
      const gmail = { integration: "gmail", ...status };
      return Response.json({
        success: true,
        data: { integrations: [gmail, ...others] },
      });
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(result?: string) {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <IntegrationsPage
        returned={result ? { integration: "gmail", result } : undefined}
      />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

describe("Settings > Integrations", () => {
  it("offers to connect", async () => {
    status = { available: true };
    const user = show();
    await user.click(
      await screen.findByRole("button", { name: "Connect Gmail" }),
    );
    expect(requests).toContain("POST /api/connections/gmail/start");
  });

  it("names the connected address and disconnects after a question", async () => {
    status = CONNECTED;
    const user = show("connected");
    expect(
      await screen.findByText(/Connected as asha@example\.org\./u),
    ).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("Gmail is connected.");

    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(requests.some((request) => request.startsWith("DELETE"))).toBe(
      false,
    );
    const dialog = screen.getByRole("dialog");
    await user.click(
      [...dialog.querySelectorAll("button")].find(
        (button) => button.textContent === "Disconnect",
      )!,
    );
    expect(await screen.findByText("Gmail is disconnected.")).toBeVisible();
    expect(
      await screen.findByRole("button", { name: "Connect Gmail" }),
    ).toBeVisible();
  });

  it("points to Google's own page when Google couldn't be told", async () => {
    status = CONNECTED;
    revoked = false;
    const user = show();
    await user.click(await screen.findByRole("button", { name: "Disconnect" }));
    await user.click(
      screen.getAllByRole("button", { name: "Disconnect" }).at(-1)!,
    );
    expect(
      await screen.findByRole("link", { name: "Open your Google account" }),
    ).toHaveAttribute("href", "https://myaccount.google.com/connections");
  });

  it("says that a connection ended and offers a new one", async () => {
    status = {
      available: true,
      connection: { active: false, connected_at: "2027-01-01T10:00:00Z" },
    };
    show();
    expect(
      await screen.findByText(/Your Gmail connection has ended/u),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Connect again" })).toBeVisible();
  });

  it("offers nothing where Gmail isn't set up", async () => {
    status = { available: false };
    show();
    expect(
      await screen.findByText("Sending from Gmail isn't set up here."),
    ).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it.each([
    ["cancelled", "you cancelled on Google's page"],
    ["permission_missing", "tick 'Send email on your behalf' and try again"],
    ["expired", "took too long or was opened twice"],
    ["refused", "Google didn't confirm the account"],
    ["unavailable", "Gmail couldn't be reached"],
  ])("after Google's page: %s", async (result, text) => {
    status = { available: true };
    show(result);
    expect(await screen.findByText(new RegExp(text, "u"))).toBeVisible();
  });

  it("leaves out an integration it has no texts for", async () => {
    status = { available: true };
    others = [
      { integration: "notes", available: true },
      { integration: "constructor", available: true },
    ];
    show();
    await screen.findByRole("button", { name: "Connect Gmail" });
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  it("claims no connection because the address says so", async () => {
    status = { available: true };
    show("connected");
    await screen.findByRole("button", { name: "Connect Gmail" });
    expect(screen.queryByText("Gmail is connected.")).toBeNull();
  });

  it.each([
    [403, "Your account isn't allowed to connect integrations."],
    [503, "Your integrations couldn't be loaded. Try again in a moment."],
  ])("HTTP %i: says so", async (code, text) => {
    status = code;
    show();
    await waitFor(
      () => expect(screen.getByRole("alert")).toHaveTextContent(text),
      {
        timeout: 4_000,
      },
    );
  });
});
