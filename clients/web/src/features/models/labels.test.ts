import { describe, expect, it } from "vitest";

import {
  checkMessage,
  errorMessage,
  testResultMessage,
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
      /ready model/,
    );
    expect(errorMessage(apiError("SOMETHING_NEW"), "Could not save.")).toBe(
      "Could not save.",
    );
    expect(errorMessage(new Error("boom"), "Could not save.")).toBe(
      "Could not save.",
    );
  });

  it("describes a check or key test by its code only", () => {
    expect(testResultMessage({ ok: true, latency_ms: 120 })).toBe(
      "The key works (120 ms).",
    );
    expect(
      testResultMessage({
        ok: false,
        latency_ms: 0,
        error_code: "auth_failed",
      }),
    ).toBe("The provider refused the key.");
    expect(checkMessage("model_not_found")).toMatch(/doesn't list this model/);
    expect(checkMessage(null)).toBe("The check didn't pass.");
  });
});
