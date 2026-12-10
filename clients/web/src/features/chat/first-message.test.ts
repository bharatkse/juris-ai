import { describe, expect, it } from "vitest";

import {
  handOffFirstMessage,
  takeFirstMessage,
} from "@/features/chat/first-message";

describe("first message hand-off", () => {
  it("returns the message once for its conversation only", () => {
    const file = new File(["x"], "x.txt", { type: "text/plain" });
    handOffFirstMessage("c1", { message: "Explain Article 21", files: [file] });

    expect(takeFirstMessage("c2")).toBeUndefined();
    expect(takeFirstMessage("c1")).toEqual({
      message: "Explain Article 21",
      files: [file],
    });
    expect(takeFirstMessage("c1")).toBeUndefined();
  });
});
