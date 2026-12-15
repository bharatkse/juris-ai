import { describe, expect, it } from "vitest";

import { errorMessage, testResultMessage } from "@/features/models/labels";
import { ApiError } from "@/lib/api/errors";

function apiError(
  code: string,
  message = "llm.routing: model must be in the catalog",
) {
  return new ApiError({ code, message, httpStatus: 422 });
}

describe("model settings messages", () => {
  it("maps known codes to plain sentences", () => {
    expect(
      errorMessage(apiError("LLM_CREDENTIAL_VERSION_CONFLICT"), "me", "x"),
    ).toMatch(/changed since you loaded it/);
    expect(
      errorMessage(apiError("CREDENTIAL_TRANSPORT_KEY_INVALID"), "admin", "x"),
    ).toMatch(/sent securely/);
  });

  it("shows the server's validation message to admins only", () => {
    const error = apiError("SETTINGS_INVALID_VALUE");
    expect(errorMessage(error, "admin", "x")).toBe(error.message);
    expect(errorMessage(error, "me", "x")).toBe("That model can't be chosen.");
  });

  it("falls back for anything else", () => {
    expect(errorMessage(new Error("boom"), "me", "Could not save.")).toBe(
      "Could not save.",
    );
    expect(
      errorMessage(apiError("SOMETHING_NEW"), "me", "Could not save."),
    ).toBe("Could not save.");
  });

  it("describes a key test without the provider's words", () => {
    expect(testResultMessage({ ok: true, latency_ms: 120 })).toBe(
      "The key works (120 ms).",
    );
    expect(
      testResultMessage({
        ok: false,
        latency_ms: 0,
        error_code: "PROVIDER_AUTH_FAILED",
      }),
    ).toBe("The provider refused the key.");
    expect(testResultMessage({ ok: false, latency_ms: 0 })).toBe(
      "The key didn't work.",
    );
  });
});
