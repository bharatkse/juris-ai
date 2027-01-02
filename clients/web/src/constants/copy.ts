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
  approvalNotConnected:
    "Gmail isn't connected, or its connection has ended. Connect it in Settings to approve this.",
  approvalNeedsConfirmation:
    "One more step: confirm with Google. Nothing has been sent yet.",
  googleQuestionLoading: "Loading Google's question…",
  googleQuestionFailed:
    "Google's question couldn't be loaded, so it can't be allowed yet.",
  approvalAcceptedByGmail:
    "Accepted by Gmail. If it can't be delivered, Gmail tells you in your inbox.",
  approvalDeclined: "Not sent: you didn't allow it.",
  approvalCheckAgain: "Check again asks how it ended, and never sends it.",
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
  approvalNotSentConnectionEnded:
    "Not sent: your Gmail connection has ended. Connect it again in Settings, then review the message again.",
  approvalNotSentConnectionChanged:
    "Not sent: the Gmail connection changed since you approved this. Review it again.",
  approvalNotSentGmailUnavailable:
    "Not sent: Gmail couldn't be reached. Retry in a moment.",
  approvalNotSentRecipient:
    "Not sent: this address isn't on the list of people who can be written to. Ask an administrator.",
  approvalNotSentToSelf:
    "Not sent: this is your own address. Gmail would send it without asking you.",
  approvalNotSentInvalid:
    "Not sent: the message has something Gmail doesn't accept here, such as a copy to others.",
  approvalNotSentGoogleLimit:
    "Not sent: the limit on requests to Google is reached for now.",
  approvalNotSentMismatch:
    "Not sent: Google asked about something other than the message you approved. Tell an administrator.",
  approvalNotSentRepeated:
    "Not sent: Google asked again after you allowed it. Retry to start over.",
  approvalNotSentUnanswered:
    "Not sent: Google's question wasn't answered in time. Ask again to send it.",
  approvalNotSentGoogle: "Not sent: Google doesn't allow it.",
  approvalNotSentAdmin:
    "Not sent: your Google administrator doesn't allow it. Ask them for access.",
  approvalRetryFailed: "That retry didn't work.",
  integrationsUnavailable:
    "Your integrations couldn't be loaded. Try again in a moment.",
  integrationsNotPermitted: "Your account isn't allowed to connect integrations.",
  integrationsNone: "No integrations are set up here.",
  gmailHowItSends:
    "Emails go out from your address. Each one needs your approval, and Google asks you again.",
  gmailNotSetUp: "Sending from Gmail isn't set up here.",
  gmailEnded:
    "Your Gmail connection has ended. Connect it again to send from it.",
  gmailConnected: "Gmail is connected.",
  gmailCancelled: "Gmail wasn't connected: you cancelled on Google's page.",
  gmailPermissionMissing:
    "Gmail isn't connected. On Google's page, tick 'Send email on your behalf' and try again.",
  gmailExpired:
    "Gmail wasn't connected: that took too long or was opened twice. Try again.",
  gmailRefused: "Gmail wasn't connected: Google didn't confirm the account.",
  gmailUnavailable: "Gmail couldn't be reached. Try again in a moment.",
  gmailNotPermitted: "Your account isn't allowed to send emails.",
  gmailAlreadyConnected: "Gmail is already connected. Disconnect it first.",
  gmailDisconnectConfirm:
    "Emails can't be sent from your address any more. One that waits for you to confirm it isn't sent.",
  gmailDisconnected: "Gmail is disconnected.",
  gmailNotRevoked:
    "Gmail is disconnected here, but Google couldn't be told. Remove the access in your Google account.",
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
