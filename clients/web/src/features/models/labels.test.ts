import { describe, expect, it } from "vitest";

import {
  checkMessage,
  errorMessage,
  newestFirst,
  timeAgo,
} from "@/features/models/labels";
import { ApiError } from "@/lib/api/errors";

function apiError(code: string) {
  return new ApiError({
    code,
    message: "the server's own words",
    httpStatus: 422,
  });
}

describe("model settings messages", () => {
  it("maps known codes to plain sentences, never the server's text", () => {
    expect(
      errorMessage(apiError("CREDENTIAL_TRANSPORT_KEY_INVALID"), "x"),
    ).toMatch(/sent securely/);
    expect(errorMessage(apiError("LLM_MODEL_NOT_SELECTABLE"), "x")).toMatch(
      /can't be picked/,
    );
    expect(errorMessage(apiError("SOMETHING_NEW"), "Could not save.")).toBe(
      "Could not save.",
    );
    expect(errorMessage(new Error("boom"), "Could not save.")).toBe(
      "Could not save.",
    );
  });

  it("describes a check by its code only", () => {
    expect(checkMessage("rate_limited")).toBe("rate limited");
    expect(checkMessage(null)).toBe("the check didn't pass");
  });

  it("says how long ago a sync was", () => {
    const now = new Date("2026-12-16T12:00:00Z");
    expect(timeAgo("2026-12-16T11:59:30Z", now)).toBe("just now");
    expect(timeAgo("2026-12-16T11:55:00Z", now)).toBe("5 minutes ago");
    expect(timeAgo("2026-12-16T09:00:00Z", now)).toBe("3 hours ago");
    expect(timeAgo("2026-12-15T11:00:00Z", now)).toBe("yesterday");
    expect(timeAgo("2026-10-01T12:00:00Z", now)).toBe("76 days ago");
  });

  it("sorts models newest first, undated last, then by id descending", () => {
    const model = (name: string, created: string | null) => ({
      id: name,
      model: name,
      label: name,
      roles: ["routing" as const, "query" as const],
      status: "ready" as const,
      is_latest: false,
      provider_created_at: created,
    });
    const sorted = [
      model("a", null),
      model("old", "2025-01-01T00:00:00Z"),
      model("b", null),
      model("new", "2026-01-01T00:00:00Z"),
    ].sort(newestFirst);
    expect(sorted.map((m) => m.model)).toEqual(["new", "old", "b", "a"]);
  });
});
