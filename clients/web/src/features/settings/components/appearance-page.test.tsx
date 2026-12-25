// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const theme = vi.hoisted(() => ({
  theme: "light",
  resolvedTheme: "light",
  setTheme: vi.fn(),
}));
vi.mock("@/features/theme/provider", () => ({ useTheme: () => theme }));
vi.mock("@/features/preferences/queries", () => ({
  usePreferences: () => ({ data: { language: "en", timezone: "UTC" } }),
  useSavePreferences: () => ({ mutateAsync: vi.fn() }),
  usePreferencesPersistence: () => "local",
}));

import { AppearancePage } from "./appearance-page";
import { GeneralPage } from "./general-page";

afterEach(cleanup);

describe("Appearance settings", () => {
  it("owns the theme switch", () => {
    render(<AppearancePage />);
    expect(
      screen.getByRole("heading", { level: 1, name: "Appearance" }),
    ).toBeInTheDocument();
    const toggle = screen.getByRole("switch", { name: "Dark theme" });
    expect(toggle).toBeEnabled();
    toggle.click();
    expect(theme.setTheme).toHaveBeenCalledWith("dark");
  });

  it("is no longer on General", () => {
    render(<GeneralPage />);
    expect(
      screen.getByRole("heading", { level: 1, name: "General" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Dark theme" })).toBeNull();
  });
});
