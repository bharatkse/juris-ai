import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { POST } from "@/app/api/backend/[...path]/route";
import { authenticatedBackendFetch } from "@/lib/server/auth";

vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => ({ value: "token" }) }),
}));
vi.mock("@/lib/server/auth", async (original) => ({
  ...(await original<typeof import("@/lib/server/auth")>()),
  isSameOriginRequest: () => true,
  authenticatedBackendFetch: vi.fn(async () => ({
    response: new Response("{}", { status: 200 }),
  })),
}));

beforeEach(() => vi.mocked(authenticatedBackendFetch).mockClear());

describe("how long the proxy waits for the API", () => {
  it.each([
    // An approved send alone may take 70 s, and the answer comes after it.
    ["approvals/appr_1", 600_000],
    ["approvals/appr_1/resume", 600_000],
    ["chat/stream", 600_000],
    ["conversations", undefined],
  ])("%s: %s ms", async (path, timeoutMs) => {
    await POST(
      new NextRequest(`http://localhost/api/backend/${path}`, {
        method: "POST",
      }),
      { params: Promise.resolve({ path: path.split("/") }) },
    );
    expect(
      vi.mocked(authenticatedBackendFetch).mock.calls[0]?.[0],
    ).toMatchObject({
      path,
      timeoutMs,
    });
  });
});
