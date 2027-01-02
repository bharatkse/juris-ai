/**
 * For requests that carry an agent's turn on: chat, and deciding or retrying
 * an approval, which first sends the message and then waits for the answer.
 * Both the browser and the proxy (app/api/backend) wait this long.
 */
export const AGENT_REQUEST_TIMEOUT_MS = 600_000;

/** For a user's connections: longer than the API waits for the gateway (25 s). */
export const CONNECTION_REQUEST_TIMEOUT_MS = 30_000;
