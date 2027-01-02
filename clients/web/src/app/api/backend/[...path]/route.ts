import { cookies } from "next/headers";
import { type NextRequest, NextResponse } from "next/server";

import {
  AGENT_REQUEST_TIMEOUT_MS,
  CONNECTION_REQUEST_TIMEOUT_MS,
} from "@/lib/api/timeouts";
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

export const dynamic = "force-dynamic";
export const maxDuration = 600;

/** By the first part of the path; the rest wait the usual time. */
const TIMEOUTS_MS: Partial<Record<string, number>> = {
  chat: AGENT_REQUEST_TIMEOUT_MS,
  approvals: AGENT_REQUEST_TIMEOUT_MS,
  connections: CONNECTION_REQUEST_TIMEOUT_MS,
};

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

function forwardedHeaders(request: NextRequest): Headers {
  const headers = new Headers();

  for (const name of [
    "accept",
    "content-type",
    "if-match",
    "if-none-match",
  ]) {
    const value = request.headers.get(name);
    if (value) {
      headers.set(name, value);
    }
  }

  return headers;
}

function validPath(segments: string[]): boolean {
  if (!segments.length || segments[0]?.toLowerCase() === "auth") {
    return false;
  }

  // Answered by app/api/connections/[integration]: what it holds isn't for the page.
  if (
    /^connections\/[^/]+\/(?:start|finish)$/iu.test(segments.join("/"))
  ) {
    return false;
  }

  return segments.every(
    (segment) =>
      segment.length > 0 &&
      segment !== "." &&
      segment !== ".." &&
      !segment.includes("/") &&
      !segment.includes("\\"),
  );
}

async function proxy(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  if (
    request.method !== "GET" &&
    request.method !== "HEAD" &&
    !isSameOriginRequest(request)
  ) {
    return bffError(403, "FORBIDDEN", "Cross-origin requests are not allowed.");
  }

  const { path: segments } = await context.params;
  if (!validPath(segments)) {
    return bffError(
      404,
      "RESOURCE_NOT_FOUND",
      "This service isn't available right now. Try again later.",
    );
  }

  const cookieStore = await cookies();
  const accessToken = cookieStore.get(ACCESS_TOKEN_COOKIE)?.value;
  const refreshToken = cookieStore.get(REFRESH_TOKEN_COOKIE)?.value;

  if (!accessToken && !refreshToken) {
    return bffError(401, "UNAUTHORIZED", "Please sign in to continue.");
  }

  const bytes =
    request.method === "GET" || request.method === "HEAD"
      ? undefined
      : await request.arrayBuffer();
  const body = bytes && bytes.byteLength > 0 ? bytes : undefined;
  const backendPath = `${segments.map(encodeURIComponent).join("/")}${
    request.nextUrl.search
  }`;

  try {
    const result = await authenticatedBackendFetch({
      path: backendPath,
      accessToken,
      refreshToken,
      timeoutMs: TIMEOUTS_MS[segments[0] ?? ""],
      init: {
        method: request.method,
        headers: forwardedHeaders(request),
        body,
      },
    });
    const response = await relayBackendResponse(result.response);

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

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
