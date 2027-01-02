import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { POST as proxy } from "@/app/api/backend/[...path]/route";
import { POST as callback } from "@/app/api/connections/[integration]/callback/route";
import { POST as start } from "@/app/api/connections/[integration]/start/route";

const ORIGIN = "http://localhost:3100";
const GOOGLE = "https://accounts.google.com/o/oauth2/v2/auth?state=s";

let jar: Record<string, string>;
let api: ReturnType<typeof vi.fn<(url: string, init: RequestInit) => Response>>;

vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => (jar[name] ? { value: jar[name] } : undefined),
  }),
}));

beforeEach(() => {
  jar = { juris_access_token: "session" };
  api = vi.fn(() => new Response("{}", { status: 500 }));
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
    api(String(url), init),
  );
});

const answers = (data: unknown, status = 200) =>
  api.mockImplementation(() =>
    Response.json({ success: status === 200, data }, { status }),
  );

describe("starting", () => {
  const post = (origin = ORIGIN, integration = "gmail") =>
    start(
      new Request(`${ORIGIN}/api/connections/gmail/start`, {
        method: "POST",
        headers: { origin },
      }),
      { params: Promise.resolve({ integration }) },
    );

  it("gives the page Google's address and keeps the proof in a cookie", async () => {
    answers({ url: GOOGLE, flow: "the-proof" });

    const response = await post();

    expect(await response.json()).toMatchObject({ data: { url: GOOGLE } });
    const cookie = response.headers.get("set-cookie") ?? "";
    expect(cookie).toContain("juris_connection_flow=the-proof");
    for (const attribute of [
      "HttpOnly",
      "Secure",
      "SameSite=none",
      "Path=/api/connections/gmail/callback",
      "Max-Age=600",
    ]) {
      expect(cookie).toContain(attribute);
    }
  });

  it("doesn't show the page the proof", async () => {
    answers({ url: GOOGLE, flow: "the-proof" });
    expect(await (await post()).text()).not.toContain("the-proof");
  });

  it("starts nothing for another site or without a session", async () => {
    expect((await post("https://evil.example")).status).toBe(403);
    jar = {};
    expect((await post()).status).toBe(401);
    expect(api).not.toHaveBeenCalled();
  });

  it("keeps the proof for the integration that was started", async () => {
    answers({ url: GOOGLE, flow: "the-proof" });
    const response = await post(ORIGIN, "google-drive");
    expect(api.mock.calls[0]![0]).toMatch(
      /\/connections\/google-drive\/start$/u,
    );
    expect(response.headers.get("set-cookie")).toContain(
      "Path=/api/connections/google-drive/callback",
    );
  });

  it.each(["../auth", "a/b", "Gmail", ""])(
    "knows no integration %j",
    async (name) => {
      expect((await post(ORIGIN, name)).status).toBe(404);
      expect(api).not.toHaveBeenCalled();
    },
  );

  it("sends the browser to an https address only", async () => {
    answers({ url: "javascript:alert(1)", flow: "the-proof" });
    const response = await post();
    expect(response.status).toBe(502);
    expect(response.headers.get("set-cookie")).toBeNull();
  });
});

describe("coming back from Google", () => {
  const post = (fields: Record<string, string>, integration = "gmail") =>
    callback(
      new Request(`${ORIGIN}/api/connections/gmail/callback`, {
        method: "POST",
        headers: { origin: "https://accounts.google.com" },
        body: new URLSearchParams(fields),
      }),
      { params: Promise.resolve({ integration }) },
    );
  const result = (response: Response) =>
    response.headers
      .get("location")
      ?.replace("/settings/integrations?integration=gmail&result=", "");

  beforeEach(() => {
    // Google's POST brings no session.
    jar = { juris_connection_flow: "the-proof" };
  });

  it("passes the code on and goes back to Settings without it", async () => {
    answers({ result: "connected" });

    const response = await post({ state: "the-state", code: "the-code" });

    const [url, init] = api.mock.calls[0]!;
    expect(url).toMatch(/\/api\/v1\/connections\/gmail\/finish$/u);
    expect(JSON.parse(String(init.body))).toEqual({
      flow: "the-proof",
      state: "the-state",
      code: "the-code",
    });
    expect(new Headers(init.headers).has("authorization")).toBe(false);
    expect(response.status).toBe(303);
    expect(result(response)).toBe("connected");
    // The cookie works once.
    expect(response.headers.get("set-cookie")).toContain("Max-Age=0");
  });

  it.each([
    "connected",
    "permission_missing",
    "expired",
    "refused",
    "unavailable",
  ])("says %s", async (answer) => {
    answers({ result: answer });
    expect(result(await post({ state: "s", code: "c" }))).toBe(answer);
  });

  it.each<[string, Record<string, string>, string]>([
    ["the user cancelled", { state: "s", error: "access_denied" }, "cancelled"],
    ["Google refused", { state: "s", error: "server_error" }, "refused"],
    ["there is no code", { state: "s" }, "refused"],
    [
      "the code is far too long",
      { state: "s", code: "c".repeat(5000) },
      "refused",
    ],
  ])("asks the API nothing when %s", async (_name, fields, expected) => {
    expect(result(await post(fields))).toBe(expected);
    expect(api).not.toHaveBeenCalled();
  });

  it("does nothing without the cookie of the start", async () => {
    jar = { juris_access_token: "session" };
    expect(result(await post({ state: "s", code: "c" }))).toBe("expired");
    expect(api).not.toHaveBeenCalled();
  });

  it("knows no integration with a made-up name", async () => {
    const response = await post(
      { state: "s", code: "c" },
      "x&result=connected",
    );
    expect(response.status).toBe(404);
    expect(response.headers.get("location")).toBeNull();
    expect(api).not.toHaveBeenCalled();
  });

  it("never puts an unknown answer into the address", async () => {
    answers({ result: "x&next=https://evil.example" });
    expect(result(await post({ state: "s", code: "c" }))).toBe("unavailable");
    answers({}, 503);
    expect(result(await post({ state: "s", code: "c" }))).toBe("unavailable");
  });
});

it.each([
  ["connections/gmail/start", 404],
  ["connections/gmail/finish", 404],
  ["Connections/Gmail/Start", 404],
  ["connections/google-drive/start", 404],
  ["connections/gmail", 200],
  ["connections", 200],
])("the general proxy answers %s with %i", async (path, status) => {
  answers({});
  const response = await proxy(
    new NextRequest(`${ORIGIN}/api/backend/${path}`, { method: "POST" }),
    { params: Promise.resolve({ path: path.split("/") }) },
  );
  expect(response.status).toBe(status);
});
