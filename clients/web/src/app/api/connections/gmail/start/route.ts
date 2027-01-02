import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { z } from "zod";

import { CONNECTION_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import {
  ACCESS_TOKEN_COOKIE,
  authenticatedBackendFetch,
  bffError,
  clearSessionCookies,
  isSameOriginRequest,
  REFRESH_TOKEN_COOKIE,
  relayBackendResponse,
  serviceUnavailable,
  setSessionCookies,
} from "@/lib/server/auth";
import { setGmailFlowCookie } from "@/lib/server/gmail-flow";

export const dynamic = "force-dynamic";

const startedSchema = z.object({
  data: z.object({
    url: z.string().startsWith("https://"),
    flow: z.string().min(1),
  }),
});

/**
 * Start connecting Gmail. The page gets Google's address only: the proof of who
 * started goes into a cookie it can't read.
 */
export async function POST(request: Request): Promise<NextResponse> {
  if (!isSameOriginRequest(request)) {
    return bffError(403, "FORBIDDEN", "Cross-origin requests are not allowed.");
  }
  const cookieStore = await cookies();
  const accessToken = cookieStore.get(ACCESS_TOKEN_COOKIE)?.value;
  const refreshToken = cookieStore.get(REFRESH_TOKEN_COOKIE)?.value;
  if (!accessToken && !refreshToken) {
    return bffError(401, "UNAUTHORIZED", "Please sign in to continue.");
  }

  try {
    const result = await authenticatedBackendFetch({
      path: "connections/gmail/start",
      accessToken,
      refreshToken,
      timeoutMs: CONNECTION_REQUEST_TIMEOUT_MS,
      init: { method: "POST", headers: { Accept: "application/json" } },
    });
    let response: NextResponse;
    if (result.response.ok) {
      const { data } = startedSchema.parse(await result.response.json());
      response = NextResponse.json(
        { success: true, data: { url: data.url }, metadata: {} },
        { headers: { "Cache-Control": "no-store" } },
      );
      setGmailFlowCookie(response, data.flow);
    } else {
      response = await relayBackendResponse(result.response);
    }
    if (result.refreshedTokens) {
      setSessionCookies(response, result.refreshedTokens);
    }
    if (result.clearSession) {
      clearSessionCookies(response);
    }
    return response;
  } catch {
    return serviceUnavailable();
  }
}
