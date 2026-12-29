import { describe, expect, it } from "vitest";

import { memorySaveError } from "@/features/memory/errors";
import { ApiError } from "@/lib/api/errors";

function apiError(code: string, httpStatus: number, message = "Server says no.") {
  return new ApiError({ code, httpStatus, message });
}

describe("memorySaveError", () => {
  it("treats MEMORY_DISABLED as memory being off", () => {
    expect(memorySaveError(apiError("MEMORY_DISABLED", 409))).toEqual({
      kind: "disabled",
    });
  });

  it.each([
    ["MEMORY_CONTENT_REJECTED", 422],
    ["MEMORY_CONTENT_INVALID", 422],
    ["VALIDATION_ERROR", 422],
    ["MEMORY_DUPLICATE", 409],
    ["MEMORY_LIMIT_REACHED", 409],
  ])("shows the server's message inline for %s", (code, status) => {
    expect(memorySaveError(apiError(code, status, "Too long."))).toEqual({
      kind: "inline",
      message: "Too long.",
    });
  });

  it("toasts anything else", () => {
    expect(memorySaveError(apiError("INTERNAL_SERVER_ERROR", 500, "Oops."))).toEqual({
      kind: "toast",
      message: "Oops.",
    });
    expect(memorySaveError("boom")).toEqual({ kind: "toast", message: "Could not save." });
  });
});
