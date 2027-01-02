import type { NextResponse } from "next/server";

/** Proves, when a vendor sends the browser back, that it is the same one. */
export const CONNECTION_FLOW_COOKIE = "juris_connection_flow";

/** As long as the API accepts it. */
const MAX_AGE_S = 10 * 60;

/** As the API names integrations, such as `gmail`. It ends up in addresses. */
export function isIntegrationName(name: string): boolean {
  return /^[a-z0-9][a-z0-9-]{0,62}$/u.test(name);
}

/**
 * The cookie goes to this integration's callback address only, so two sign-ins
 * at once don't mix. Google answers with a POST from its own site, which brings
 * no `Lax` cookie: this one is `SameSite=None`, and the session's cookies stay
 * as they are.
 */
export function setConnectionFlowCookie(
  response: NextResponse,
  integration: string,
  flow: string,
): void {
  response.cookies.set(CONNECTION_FLOW_COOKIE, flow, {
    httpOnly: true,
    secure: true,
    sameSite: "none",
    path: `/api/connections/${integration}/callback`,
    maxAge: flow ? MAX_AGE_S : 0,
  });
}
