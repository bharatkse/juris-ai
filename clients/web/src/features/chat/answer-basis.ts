import type { Message } from "@/types/api";

/**
 * The sentences older answers start with: until the backend marked these
 * answers with `answer_basis` alone, it prefixed one of them to the text.
 * Stored messages keep it, so it is stripped here and shown as the badge.
 * Kept in step with `GENERAL_KNOWLEDGE_LABEL` / `LIBRARY_DISABLED_LABEL`
 * in the backend's `agents/runtime/continuation.py`.
 */
export const LEGACY_NOT_FOUND_LABEL =
  "Not found in the indexed library; this is general information, not a cited source.";
export const LEGACY_SEARCH_OFF_LABEL =
  "Document search isn't enabled in this deployment; this answer is general information, not a cited source.";

export const GENERAL_INFORMATION_BADGE = "General information";

/**
 * Shown with a drafted document (`metadata.intent` is `drafting`, the
 * planner's DRAFTING intent). The text itself carries no such note.
 */
export const DRAFT_REVIEW_NOTICE = "Review with a lawyer before use";

export const GENERAL_INFORMATION_TIPS = {
  noMatch:
    "No matching passage was found in the library. This answer draws on general legal knowledge and has no citations. Verify it before relying on it.",
  searchOff:
    "Document search isn't enabled, so this answer draws on general legal knowledge and has no citations. Verify it before relying on it.",
} as const;

/** Why an answer is general information: no library match, or no search. */
export type GeneralInformationReason = keyof typeof GENERAL_INFORMATION_TIPS;

export interface PresentedAnswer {
  /** The answer text without any legacy label: what is shown and copied. */
  content: string;
  /** Set when the answer gets the "General information" badge. */
  generalInformation: GeneralInformationReason | null;
  /** Set when the answer is a drafted document: show DRAFT_REVIEW_NOTICE. */
  drafted: boolean;
}

// A label at the very start, optionally wrapped in Markdown emphasis.
function stripLeadingLabel(
  content: string,
  label: string,
): string | null {
  const text = content.trimStart();
  for (const mark of ["", "*", "_", "**"]) {
    const wrapped = `${mark}${label}${mark}`;
    if (text.startsWith(wrapped)) {
      return text.slice(wrapped.length).trimStart();
    }
  }
  return null;
}

/**
 * How an assistant answer is shown: its text, and whether it carries the
 * "General information" badge (`answer_basis` is `general_knowledge`, or the
 * text starts with a legacy label). `ragOn` is false when the deployment has
 * document search off, which picks the tooltip.
 */
export function presentAnswer(
  message: Pick<Message, "content" | "metadata"> & {
    answer_basis?: string | null;
  },
  ragOn: boolean,
): PresentedAnswer {
  const basis = message.answer_basis ?? message.metadata.answer_basis;
  const drafted = message.metadata.intent === "drafting";
  const afterSearchOff = stripLeadingLabel(
    message.content,
    LEGACY_SEARCH_OFF_LABEL,
  );
  if (afterSearchOff !== null) {
    return { content: afterSearchOff, generalInformation: "searchOff", drafted };
  }
  const afterNotFound = stripLeadingLabel(
    message.content,
    LEGACY_NOT_FOUND_LABEL,
  );
  if (afterNotFound !== null) {
    return { content: afterNotFound, generalInformation: "noMatch", drafted };
  }
  return {
    content: message.content,
    generalInformation:
      basis === "general_knowledge" ? (ragOn ? "noMatch" : "searchOff") : null,
    drafted,
  };
}
