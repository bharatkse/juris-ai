import { describe, expect, it } from "vitest";

import { deleteChatDescription } from "./copy";

describe("deleteChatDescription", () => {
  it("names the server's number of days", () => {
    expect(deleteChatDescription(30)).toContain(
      "It will be deleted from Juris AI after 30 days.",
    );
    expect(deleteChatDescription(1)).toContain("after 1 day.");
  });

  it.each([null, undefined])("promises no date for %s", (days) => {
    expect(deleteChatDescription(days)).not.toMatch(/\d|after|will be/u);
  });

  it.each([30, null])("says memories are kept and where they are", (days) => {
    expect(deleteChatDescription(days)).toContain(
      "Memories saved from it are kept. You can delete them in Settings → Memory.",
    );
  });
});
