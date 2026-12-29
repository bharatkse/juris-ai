import { describe, expect, it } from "vitest";

import {
  LEGACY_NOT_FOUND_LABEL,
  LEGACY_SEARCH_OFF_LABEL,
  presentAnswer,
} from "@/features/chat/answer-basis";

const BODY = "Article 21 protects life and personal liberty.";

describe("presentAnswer", () => {
  it("marks a drafted document (metadata.intent drafting) for the review notice", () => {
    const drafted = presentAnswer(
      { content: BODY, metadata: { intent: "drafting", answer_basis: "general_knowledge" } },
      false,
    );
    expect(drafted).toEqual({ content: BODY, generalInformation: "searchOff", drafted: true });
    expect(presentAnswer({ content: BODY, metadata: { intent: null } }, true).drafted).toBe(false);
  });

  it("badges an answer whose answer_basis is general_knowledge", () => {
    expect(
      presentAnswer({ content: BODY, metadata: {}, answer_basis: "general_knowledge" }, true),
    ).toEqual({ content: BODY, generalInformation: "noMatch", drafted: false });
  });

  it("reads answer_basis from the metadata (the stream's response_metadata)", () => {
    expect(
      presentAnswer({ content: BODY, metadata: { answer_basis: "general_knowledge" } }, true)
        .generalInformation,
    ).toBe("noMatch");
  });

  it("uses the search-off tip when the deployment has RAG off", () => {
    expect(
      presentAnswer({ content: BODY, metadata: {}, answer_basis: "general_knowledge" }, false)
        .generalInformation,
    ).toBe("searchOff");
  });

  it.each(["library", "tool_evidence", null, undefined])(
    "leaves a %s answer unbadged and unchanged",
    (basis) => {
      expect(
        presentAnswer({ content: BODY, metadata: {}, answer_basis: basis }, true),
      ).toEqual({ content: BODY, generalInformation: null, drafted: false });
    },
  );

  it.each([
    [LEGACY_NOT_FOUND_LABEL, "noMatch"],
    [LEGACY_SEARCH_OFF_LABEL, "searchOff"],
  ] as const)("strips the legacy sentence %s and badges the answer", (label, reason) => {
    for (const content of [
      `${label}\n\n${BODY}`,
      `  *${label}*\n\n${BODY}`,
      `**${label}** ${BODY}`,
    ]) {
      // Old rows also carry answer_basis; the sentence alone is enough.
      expect(presentAnswer({ content, metadata: {} }, true)).toEqual({
        content: BODY,
        generalInformation: reason,
        drafted: false,
      });
    }
  });

  it("keeps a legacy sentence that is quoted mid-answer", () => {
    const content = `${BODY}\n\nThe app once said: ${LEGACY_NOT_FOUND_LABEL}`;
    expect(presentAnswer({ content, metadata: {} }, true)).toEqual({
      content,
      generalInformation: null,
      drafted: false,
    });
  });
});
