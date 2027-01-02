import type { NextResponse } from "next/server";

/** Proves, when Google sends the browser back, that it is the same one. */
export const GMAIL_FLOW_COOKIE = "juris_gmail_flow";

/** The only address the cookie is sent to. */
export const GMAIL_CALLBACK_PATH = "/api/connections/gmail/callback";

/** As long as the API accepts it. */
const MAX_AGE_S = 10 * 60;

/**
 * Google answers with a POST from its own site, which brings no `Lax` cookie:
 * this one is `SameSite=None`, and the session's cookies stay as they are.
 */
export function setGmailFlowCookie(response: NextResponse, flow: string): void {
  response.cookies.set(GMAIL_FLOW_COOKIE, flow, {
    httpOnly: true,
    secure: true,
    sameSite: "none",
    path: GMAIL_CALLBACK_PATH,
    maxAge: flow ? MAX_AGE_S : 0,
  });
}
