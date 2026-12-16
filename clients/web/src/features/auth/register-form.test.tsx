// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const router = { replace: vi.fn(), refresh: vi.fn(), push: vi.fn() };
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
const apiFetch = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("sonner", () => ({ toast }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  apiFetch,
}));

import { RegisterForm } from "./register-form";

async function fillAndSubmit() {
  await userEvent.type(screen.getByLabelText("Email"), "a@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "password123");
  await userEvent.type(
    screen.getByLabelText("Confirm password"),
    "password123",
  );
  await userEvent.click(screen.getByRole("button", { name: "Create account" }));
}

describe("RegisterForm", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(cleanup);

  it("goes straight to the next path without a toast", async () => {
    apiFetch.mockResolvedValue({ authenticated: true });
    render(<RegisterForm nextPath="/app" />);
    await fillAndSubmit();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/app"));
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("sends an unauthenticated result to sign in", async () => {
    apiFetch.mockResolvedValue({ authenticated: false });
    render(<RegisterForm nextPath="/app" />);
    await fillAndSubmit();

    await waitFor(() =>
      expect(router.replace).toHaveBeenCalledWith(
        "/login?registered=1&next=%2Fapp",
      ),
    );
    expect(toast.success).not.toHaveBeenCalled();
  });
});
