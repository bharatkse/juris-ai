import { NextResponse } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { authCookieSecure } from "@/config/server";
import {
  authenticatedBackendFetch,
  isSameOriginRequest,
  REFRESH_TOKEN_COOKIE,
  refreshTokens,
  relayBackendResponse,
  setSessionCookies,
} from "@/lib/server/auth";

describe("isSameOriginRequest", () => {
  it("allows missing Origin for non-browser clients", () => {
    expect(
      isSameOriginRequest(new Request("http://127.0.0.1:3100/api/auth/login")),
    ).toBe(true);
  });

  it("treats localhost and 127.0.0.1 as the same loopback origin", () => {
    expect(
      isSameOriginRequest(
        new Request("http://127.0.0.1:3100/api/auth/login", {
          headers: { origin: "http://localhost:3100" },
        }),
      ),
    ).toBe(true);
    expect(
      isSameOriginRequest(
        new Request("http://localhost:3100/api/auth/register", {
          headers: {
            origin: "http://127.0.0.1:3100",
            host: "localhost:3100",
          },
        }),
      ),
    ).toBe(true);
  });

  it("rejects a different site", () => {
    expect(
      isSameOriginRequest(
        new Request("http://127.0.0.1:3100/api/auth/login", {
          headers: { origin: "https://attacker.example" },
        }),
      ),
    ).toBe(false);
  });
});

describe("relayBackendResponse", () => {
  it("relays SSE as a live stream with anti-buffering headers", async () => {
    const encoder = new TextEncoder();
    let source!: ReadableStreamDefaultController<Uint8Array>;
    const upstream = new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          source = controller;
          controller.enqueue(encoder.encode("event: message\n"));
        },
      }),
      {
        headers: {
          "content-type": "text/event-stream; charset=utf-8",
          connection: "keep-alive",
          "x-accel-buffering": "no",
          "x-request-id": "req-relay",
        },
      },
    );

    const relayed = await relayBackendResponse(upstream);
    expect(relayed.headers.get("cache-control")).toBe("no-cache, no-transform");
    expect(relayed.headers.get("connection")).toBe("keep-alive");
    expect(relayed.headers.get("x-accel-buffering")).toBe("no");
    expect(relayed.headers.get("x-request-id")).toBe("req-relay");

    const reader = relayed.body!.getReader();
    const first = await reader.read();
    expect(new TextDecoder().decode(first.value)).toBe("event: message\n");
    source.enqueue(encoder.encode("data: {}\n\n"));
    source.close();
    const second = await reader.read();
    expect(new TextDecoder().decode(second.value)).toBe("data: {}\n\n");
  });

  it("keeps existing buffered JSON behavior", async () => {
    const relayed = await relayBackendResponse(
      new Response('{"ok":true}', {
        headers: { "content-type": "application/json" },
      }),
    );
    expect(relayed.headers.get("cache-control")).toBe("no-store");
    await expect(relayed.text()).resolves.toBe('{"ok":true}');
  });
});

describe("refresh on 401", () => {
  const backend = "http://backend.test/api/v1/";

  function json(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  }

  const rotated = {
    access_token: "new-access",
    token_type: "bearer",
    expires_in: 3600,
    refresh_token: "new-refresh",
    refresh_expires_in: 604800,
  };

  beforeEach(() => {
    vi.stubEnv("BACKEND_API_URL", backend);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  function stubBackend(
    handler: (url: string, init: RequestInit) => Promise<Response> | Response,
  ) {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init: RequestInit = {}) =>
        handler(String(input), init),
    );
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  function bearer(init: RequestInit): string | null {
    return new Headers(init.headers).get("authorization");
  }

  it("refreshes once and retries with the new access token", async () => {
    const fetchMock = stubBackend((url, init) => {
      if (url.endsWith("/auth/access-token")) {
        expect(JSON.parse(String(init.body))).toEqual({
          refresh_token: "old-refresh",
        });
        return json({ success: true, data: rotated });
      }
      return bearer(init) === "Bearer new-access"
        ? json({ success: true, data: { ok: true } })
        : json({ detail: "expired" }, 401);
    });

    const result = await authenticatedBackendFetch({
      path: "/conversations",
      accessToken: "old-access",
      refreshToken: "old-refresh",
    });

    expect(result.response.status).toBe(200);
    expect(result.refreshedTokens?.refresh_token).toBe("new-refresh");
    expect(result.clearSession).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("clears the session when the refresh is refused", async () => {
    stubBackend(() => json({ detail: "Invalid refresh token" }, 401));

    const result = await authenticatedBackendFetch({
      path: "/conversations",
      accessToken: "old-access",
      refreshToken: "revoked-refresh",
    });

    expect(result.response.status).toBe(401);
    expect(result.refreshedTokens).toBeUndefined();
    expect(result.clearSession).toBe(true);
  });

  it("shares one refresh between parallel 401s", async () => {
    let releaseRefresh!: () => void;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const fetchMock = stubBackend(async (url, init) => {
      if (url.endsWith("/auth/access-token")) {
        await refreshGate;
        return json({ success: true, data: rotated });
      }
      return bearer(init) === "Bearer new-access"
        ? json({ success: true, data: { ok: true } })
        : json({ detail: "expired" }, 401);
    });

    const calls = Promise.all(
      ["/conversations", "/memory/items", "/capabilities"].map((path) =>
        authenticatedBackendFetch({
          path,
          accessToken: "old-access",
          refreshToken: "old-refresh",
        }),
      ),
    );
    await vi.waitFor(() => {
      const unauthorized = fetchMock.mock.calls.filter(
        ([input]) => !String(input).endsWith("/auth/access-token"),
      );
      expect(unauthorized).toHaveLength(3);
    });
    releaseRefresh();
    const results = await calls;

    const refreshCalls = fetchMock.mock.calls.filter(([input]) =>
      String(input).endsWith("/auth/access-token"),
    );
    expect(refreshCalls).toHaveLength(1);
    expect(results.map((result) => result.response.status)).toEqual([
      200, 200, 200,
    ]);
    expect(
      results.every((r) => r.refreshedTokens?.refresh_token === "new-refresh"),
    ).toBe(true);
  });

  it("refreshes again for a later 401 once the first exchange settled", async () => {
    const fetchMock = stubBackend((url) =>
      url.endsWith("/auth/access-token")
        ? json({ success: true, data: rotated })
        : json({ detail: "expired" }, 401),
    );

    await refreshTokens("old-refresh");
    await refreshTokens("old-refresh");

    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("session cookies", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  const tokens = {
    access_token: "access",
    expires_in: 3600,
    refresh_token: "refresh",
    refresh_expires_in: 604800,
  };

  function setCookieHeaders(response: NextResponse): string[] {
    return response.headers.getSetCookie();
  }

  it("sets both tokens httpOnly, Secure and SameSite=Lax by default", () => {
    const response = NextResponse.json({});
    setSessionCookies(response, tokens);

    const cookies = setCookieHeaders(response);
    expect(cookies).toHaveLength(2);
    for (const cookie of cookies) {
      expect(cookie).toMatch(/HttpOnly/iu);
      expect(cookie).toMatch(/Secure/iu);
      expect(cookie).toMatch(/SameSite=lax/iu);
      expect(cookie).toMatch(/Path=\//iu);
    }
    expect(cookies.find((c) => c.startsWith(`${REFRESH_TOKEN_COOKIE}=`))).toMatch(
      /Max-Age=604800/iu,
    );
  });

  it("drops Secure only with AUTH_COOKIE_INSECURE_DEV outside production", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("AUTH_COOKIE_INSECURE_DEV", "true");
    const response = NextResponse.json({});
    setSessionCookies(response, tokens);

    for (const cookie of setCookieHeaders(response)) {
      expect(cookie).not.toMatch(/Secure/iu);
      expect(cookie).toMatch(/HttpOnly/iu);
    }
  });
});

describe("authCookieSecure", () => {
  it("is on by default, in every environment", () => {
    expect(authCookieSecure({})).toBe(true);
    expect(authCookieSecure({ NODE_ENV: "development" })).toBe(true);
    expect(authCookieSecure({ NODE_ENV: "production" })).toBe(true);
    expect(
      authCookieSecure({ AUTH_COOKIE_INSECURE_DEV: "false", NODE_ENV: "development" }),
    ).toBe(true);
  });

  it("is off with AUTH_COOKIE_INSECURE_DEV in development", () => {
    expect(
      authCookieSecure({ AUTH_COOKIE_INSECURE_DEV: "true", NODE_ENV: "development" }),
    ).toBe(false);
  });

  it("refuses AUTH_COOKIE_INSECURE_DEV in production", () => {
    expect(() =>
      authCookieSecure({ AUTH_COOKIE_INSECURE_DEV: "true", NODE_ENV: "production" }),
    ).toThrow(/refused/u);
  });
});
