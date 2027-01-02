export interface StarterPrompt {
  id: "research" | "review" | "analyze" | "clauses" | "risks";
  title: string;
  prompt: string;
  expectsFile: boolean;
}

export const STARTER_PROMPTS: readonly StarterPrompt[] = [
  {
    id: "research",
    title: "Legal research",
    prompt: "What does the law say about …",
    expectsFile: false,
  },
  {
    id: "review",
    title: "Review contract",
    prompt: "Review this contract",
    expectsFile: true,
  },
  {
    id: "analyze",
    title: "Analyze agreement",
    prompt: "Analyze this agreement",
    expectsFile: false,
  },
  {
    id: "clauses",
    title: "Extract clauses",
    prompt: "Extract important clauses",
    expectsFile: false,
  },
  {
    id: "risks",
    title: "Identify risks",
    prompt: "Identify contractual risks",
    expectsFile: false,
  },
] as const;

export function getStarterPrompt(id: string): StarterPrompt | undefined {
  return STARTER_PROMPTS.find((starter) => starter.id === id);
}

export function starterConversationTitle(starter: StarterPrompt): string {
  return starter.title;
}

/**
 * The question before a chat is deleted. `purgeDays` is the server's; without it
 * (off, not confirmed there, or not loaded) no date is promised.
 */
export function deleteChatDescription(purgeDays?: number | null): string {
  const purge = purgeDays
    ? ` It will be deleted from Juris AI after ${purgeDays} ${purgeDays === 1 ? "day" : "days"}.`
    : "";
  return `It leaves your sidebar now, and you can't reopen it.${purge} Memories saved from it are kept. You can delete them in Settings → Memory.`;
}

export const COPY = {
  legalDisclaimer:
    "Juris AI is a research assistant, not a lawyer. It does not create an attorney–client relationship. Verify citations against the source text before relying on them.",
  memoryOffWarning:
    "Turning memory off permanently deletes every saved fact. This cannot be undone.",
  matterStorage:
    "Matters are stored in this browser for now and won't sync to other devices.",
  approvalReview:
    "Check the message below. Approve sends it exactly as shown.",
  approvalDraftLoading: "Loading the message…",
  approvalDraftFailed:
    "The message couldn't be loaded, so it can't be approved yet.",
  approvalDraftChanged:
    "Nothing was sent: this is no longer the message you were shown. Check it again.",
  approvalDraftInvalid: "This can't be sent as it is. Check:",
  approvalNoRoute: "Sending isn't set up, so this can't be approved.",
  approvalHiddenCharacters:
    "Contains characters that don't show in the message. They are marked here, such as [U+200B].",
  approvalMixedAlphabets:
    "Mixes letters from different alphabets, which can imitate another address. Check every letter.",
  approvalForeignLetters:
    "Contains letters or signs that can look like plain ones. Check that this is the right address.",
  approvalEncodedDomain:
    "Has a domain name written in code (xn--), which can imitate another one. Check that it is right.",
  approvalSending: "Sending…",
  approvalSent: "Sent.",
  approvalSentRetry:
    "Sent. The conversation couldn't continue. Retry to finish it; it won't be sent again.",
  approvalNotSent: "Not sent. Retry to send it.",
  approvalNotSentUserLimit:
    "Not sent: you've reached the limit on messages for now.",
  approvalNotSentGlobalLimit:
    "Not sent: the limit on messages from all users is reached for now.",
  approvalNotSentUnchecked:
    "Not sent: the checks before sending couldn't be completed. Retry in a moment.",
  approvalNotSentBlocked:
    "Not sent: an administrator has paused sending. Retry once it's allowed again.",
  approvalNotSentUnconfirmed:
    "Not sent: your approval couldn't be confirmed. Retry to send it.",
  approvalNotSentSetup:
    "Not sent: sending isn't set up correctly. Ask an administrator.",
  approvalRetryFailed: "That retry didn't work.",
  approvalAnswerLost:
    "The connection was lost before we heard back. This card updates if it went through. Otherwise, try again.",
  approvalNotSentExpired:
    "Not sent. This approval has expired. Ask again to send it.",
  approvalRefused: "Not sent: the request was refused.",
  approvalOutcomeUnknown:
    "This may already have been sent, but nothing confirmed it. Check whether it arrived before you ask for it again.",
  deletedChatMaySend:
    "A message from this chat may have been sent. Check whether it arrived.",
  approvalResumeFailed:
    "The conversation couldn't continue after your decision. Retry to finish it.",
  preferencesStorage:
    "These settings are stored in this browser for now and won't sync to other devices.",
  avatarStorage:
    "Your photo is stored in this browser for now and won't sync to other devices.",
  memoryStorage:
    "Memories are stored in this browser for now and won't sync to other devices.",
  answerFailed: "Something went wrong while generating the answer. Try again.",
} as const;
