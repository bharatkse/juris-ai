/**
 * For requests that carry an agent's turn on: chat, and deciding or retrying
 * an approval, which first sends the message and then waits for the answer.
 * Both the browser and the proxy (app/api/backend) wait this long.
 */
export const AGENT_REQUEST_TIMEOUT_MS = 600_000;
