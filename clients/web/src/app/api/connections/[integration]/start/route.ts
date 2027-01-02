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
import {
  isIntegrationName,
  setConnectionFlowCookie,
} from "@/lib/server/connection-flow";

export const dynamic = "force-dynamic";

const startedSchema = z.object({
  data: z.object({
    url: z.string().startsWith("https://"),
    flow: z.string().min(1),
  }),
});

/**
 * Start connecting an integration. The page gets the vendor's address only: the proof of who
 * started goes into a cookie it can't read.
 */
export async function POST(
  request: Request,
  { params }: { params: Promise<{ integration: string }> },
): Promise<NextResponse> {
  const { integration } = await params;
  if (!isIntegrationName(integration)) {
    return bffError(404, "NOT_FOUND", "There is no such integration.");
  }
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
      path: `connections/${integration}/start`,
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
      setConnectionFlowCookie(response, integration, data.flow);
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
