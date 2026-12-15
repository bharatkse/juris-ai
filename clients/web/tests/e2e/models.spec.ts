import { constants, generateKeyPairSync, privateDecrypt } from "node:crypto";

import type { Page, Route } from "@playwright/test";

import { expect, test } from "../support/api-guard";

/**
 * Settings → Models against an in-memory backend. The transport key is a
 * real RSA pair: the page encrypts with the public half, and the mock opens
 * what it receives with the private half, so the tests see exactly what
 * would reach the server (and that nothing else carries the key).
 */

const { publicKey, privateKey } = generateKeyPairSync("rsa", {
  modulusLength: 3072,
});
const jwk = publicKey.export({ format: "jwk" });
const CREDENTIAL_KEY = {
  kid: "t1",
  alg: "RSA-OAEP-256",
  public_key_jwk: {
    kty: "RSA",
    kid: "t1",
    alg: "RSA-OAEP-256",
    use: "enc",
    key_ops: ["encrypt"],
    n: jwk.n,
    e: jwk.e,
  },
};

function openTransport(ciphertextB64: string): unknown {
  const plaintext = privateDecrypt(
    {
      key: privateKey,
      padding: constants.RSA_PKCS1_OAEP_PADDING,
      oaepHash: "sha256",
    },
    Buffer.from(ciphertextB64, "base64"),
  );
  return JSON.parse(plaintext.toString("utf8"));
}

const user = {
  id: "user_models",
  email: "member@example.com",
  first_name: "Mira",
  last_name: "Member",
  gender: null,
  phone_number: null,
  date_of_birth: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

const PROVIDERS = [
  {
    provider: "local",
    configured: true,
    models: [
      { id: "qwen3:8b", reasoning: true, supports_reasoning_effort: false },
    ],
  },
  {
    provider: "groq",
    configured: true,
    models: [
      {
        id: "llama-3.3-70b-versatile",
        reasoning: false,
        supports_reasoning_effort: false,
      },
      {
        id: "openai/gpt-oss-120b",
        reasoning: true,
        supports_reasoning_effort: true,
      },
    ],
  },
  {
    provider: "xai",
    configured: false,
    models: [
      { id: "grok-4.7", reasoning: true, supports_reasoning_effort: false },
    ],
  },
];

type Json = Record<string, unknown>;

function envelope(data: unknown) {
  return JSON.stringify({ success: true, data, metadata: {} });
}

async function fulfillJson(route: Route, data: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: envelope(data),
  });
}

function role(provider: string, model: string, version = 0) {
  return {
    provider,
    model,
    temperature: null,
    max_tokens: null,
    reasoning_effort: null,
    source: version ? "db" : "env",
    locked: false,
    version,
    updated_at: null,
  };
}

/** Every request body the page sent, to check none carries the key. */
function recordBodies(page: Page): string[] {
  const bodies: string[] = [];
  page.on("request", (request) => {
    const body = request.postData();
    if (body) bodies.push(body);
  });
  return bodies;
}

async function mockBackend(
  page: Page,
  { admin = false, overrides = true, apiKeys = true, storage = true } = {},
) {
  await page.context().addCookies([
    {
      name: "juris_access_token",
      value: "e2e-access-token",
      domain: "127.0.0.1",
      path: "/",
      httpOnly: true,
      sameSite: "Lax",
    },
  ]);
  await page.route("**/api/auth/me", (route) => fulfillJson(route, user));
  await page.route("**/api/backend/conversations?*", (route) =>
    fulfillJson(route, {
      items: [],
      pagination: { offset: 0, limit: 20, total: 0, has_more: false },
    }),
  );
  await page.route("**/api/backend/capabilities", (route) =>
    fulfillJson(route, {
      rag: "enabled",
      routing_provider: "default",
      answer_provider: "groq",
      memory: true,
      can_manage_settings: admin,
      llm_user_overrides: overrides,
      llm_user_api_keys: apiKeys,
      llm_key_storage_configured: storage,
    }),
  );

  const state = {
    defaults: {
      routing: role("local", "qwen3:8b"),
      query: role("groq", "llama-3.3-70b-versatile"),
    } as Record<string, Json>,
    globalKeys: [
      {
        provider: "groq",
        configured: true,
        source: "env",
        fingerprint: null,
        updated_at: null,
        version: 0,
      },
      {
        provider: "xai",
        configured: false,
        source: "none",
        fingerprint: null,
        updated_at: null,
        version: 0,
      },
    ] as Json[],
    flags: {
      "llm.user_overrides_enabled": { value: overrides, version: 0 },
      "llm.user_api_keys_enabled": { value: apiKeys, version: 0 },
      "llm.user_allowed_models": { value: null as unknown, version: 0 },
    } as Record<string, { value: unknown; version: number }>,
    userKeys: [
      {
        user_id: "user_bob",
        email: "bob@example.com",
        provider: "xai",
        api_key_fingerprint: "9f3c",
        updated_at: "2026-12-10T09:00:00Z",
      },
    ],
    mine: {
      routing: {
        effective: { provider: "local", model: "qwen3:8b" },
        source: "global",
        fallback_reason: null,
        choice: null,
        version: 0,
        updated_at: null,
      },
      query: {
        effective: { provider: "groq", model: "llama-3.3-70b-versatile" },
        source: "global",
        fallback_reason: "model_not_allowed",
        choice: { provider: "groq", model: "openai/gpt-oss-120b" },
        version: 2,
        updated_at: "2026-12-11T09:00:00Z",
      },
    } as Record<string, Json>,
    myKeys: [
      {
        provider: "groq",
        has_own_key: false,
        global_available: true,
        api_key_fingerprint: null,
        updated_at: null,
        version: 0,
      },
      {
        provider: "xai",
        has_own_key: false,
        global_available: false,
        api_key_fingerprint: null,
        updated_at: null,
        version: 0,
      },
    ] as Json[],
    opened: [] as unknown[],
    writes: [] as { method: string; path: string; body: unknown }[],
  };

  const mySettings = () => ({
    overrides_enabled: overrides,
    api_keys_enabled: apiKeys,
    routing: state.mine.routing,
    query: state.mine.query,
    providers: PROVIDERS,
  });

  function storeKey(body: Json) {
    const payload = openTransport(String(body.ciphertext_b64)) as Json;
    state.opened.push(payload);
    return String(payload.api_key).slice(-4);
  }

  await page.route("**/api/backend/admin/settings/llm**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(
      "/api/backend/admin/settings/llm",
      "",
    );
    const method = request.method();
    const body = request.postDataJSON() as Json | null;
    if (method !== "GET") state.writes.push({ method, path, body });

    if (path === "" && method === "GET") {
      return fulfillJson(route, { ...state.defaults, providers: PROVIDERS });
    }
    if (path === "" && method === "PUT") {
      for (const [name, value] of Object.entries(body ?? {})) {
        const { version, ...rest } = value as Json;
        state.defaults[name] = {
          ...role("", ""),
          ...rest,
          source: "db",
          version: Number(version) + 1,
        };
      }
      return fulfillJson(route, { ...state.defaults, providers: PROVIDERS });
    }
    if (path === "/providers") return fulfillJson(route, state.globalKeys);
    if (path === "/credential-key") return fulfillJson(route, CREDENTIAL_KEY);
    const credential = path.match(/^\/providers\/(\w+)\/credential$/);
    if (credential && method === "PUT") {
      const fingerprint = storeKey(body!);
      const key = state.globalKeys.find((k) => k.provider === credential[1])!;
      Object.assign(key, {
        configured: true,
        source: "db",
        fingerprint,
        updated_at: "2026-12-15T10:00:00Z",
        version: Number(key.version) + 1,
      });
      return fulfillJson(route, key);
    }
    if (path === "/user-keys") {
      return fulfillJson(route, {
        items: state.userKeys,
        pagination: {
          offset: 0,
          limit: 20,
          total: state.userKeys.length,
          has_more: false,
        },
      });
    }
    const revoke = path.match(/^\/user-keys\/(\w+)\/(\w+)$/);
    if (revoke && method === "DELETE") {
      state.userKeys = state.userKeys.filter(
        (k) => !(k.user_id === revoke[1] && k.provider === revoke[2]),
      );
      return fulfillJson(route, { user_id: revoke[1], provider: revoke[2] });
    }
    return route.fallback();
  });

  await page.route("**/api/backend/admin/settings", (route) =>
    fulfillJson(
      route,
      Object.entries(state.flags).map(([key, flag]) => ({
        key,
        value: flag.value,
        default_value: key === "llm.user_allowed_models" ? null : false,
        value_type:
          key === "llm.user_allowed_models" ? "model_allowlist" : "bool",
        description: key,
        source: flag.version ? "db" : "default",
        requires_restart: false,
        locked: false,
        version: flag.version,
        is_secret: false,
        choices: [],
      })),
    ),
  );
  await page.route(
    "**/api/backend/admin/settings/llm.user_*",
    async (route) => {
      const request = route.request();
      const key = decodeURIComponent(
        new URL(request.url()).pathname.split("/").pop()!,
      );
      const body = request.postDataJSON() as {
        value: unknown;
        version: number;
      };
      state.writes.push({ method: request.method(), path: key, body });
      const flag = state.flags[key];
      flag.value = body.value;
      flag.version += 1;
      return fulfillJson(route, {
        key,
        value: flag.value,
        version: flag.version,
      });
    },
  );

  await page.route("**/api/backend/me/settings/llm**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(
      "/api/backend/me/settings/llm",
      "",
    );
    const method = request.method();
    const body = request.postDataJSON() as Json | null;
    if (method !== "GET") state.writes.push({ method, path, body });

    if (path === "" && method === "GET")
      return fulfillJson(route, mySettings());
    if (path === "/providers") return fulfillJson(route, state.myKeys);
    if (path === "/credential-key") return fulfillJson(route, CREDENTIAL_KEY);
    const credential = path.match(/^\/providers\/(\w+)\/credential$/);
    if (credential && method === "PUT") {
      const fingerprint = storeKey(body!);
      const key = state.myKeys.find((k) => k.provider === credential[1])!;
      Object.assign(key, {
        has_own_key: true,
        api_key_fingerprint: fingerprint,
        updated_at: "2026-12-15T10:00:00Z",
        version: Number(key.version) + 1,
      });
      return fulfillJson(route, key);
    }
    const roleWrite = path.match(/^\/(routing|query)$/);
    if (roleWrite && method === "PUT") {
      const { version, ...choice } = body as Json;
      state.mine[roleWrite[1]] = {
        effective: choice,
        source: "user",
        fallback_reason: null,
        choice,
        version: Number(version) + 1,
        updated_at: "2026-12-15T10:00:00Z",
      };
      return fulfillJson(route, mySettings());
    }
    if (roleWrite && method === "DELETE") {
      const current = state.mine[roleWrite[1]];
      state.mine[roleWrite[1]] = {
        ...current,
        effective:
          roleWrite[1] === "routing"
            ? { provider: "local", model: "qwen3:8b" }
            : { provider: "groq", model: "llama-3.3-70b-versatile" },
        source: "global",
        fallback_reason: null,
        choice: null,
        version: 0,
      };
      return fulfillJson(route, mySettings());
    }
    return route.fallback();
  });

  return state;
}

test("a user's key is sent encrypted, and the field is cleared", async ({
  page,
}) => {
  const state = await mockBackend(page);
  const bodies = recordBodies(page);
  const typed = "xai-user-secret-ABCD1234";

  await page.goto("/settings/models");
  const row = page.locator('[data-provider-key="xai"]');
  await expect(
    row.getByText("No key is available to you for this provider."),
  ).toBeVisible();
  await row.getByRole("button", { name: "Add key" }).click();
  const field = row.getByLabel("xAI API key");
  await expect(field).toHaveAttribute("type", "password");
  await field.fill(typed);
  await row.getByRole("button", { name: "Save key" }).click();

  await expect(page.getByText("xAI key saved.")).toBeVisible();
  await expect(row.getByText("Ends in 1234")).toBeVisible();
  // The server got exactly provider, key and a fresh iat, nothing more.
  expect(state.opened).toHaveLength(1);
  const opened = state.opened[0] as Json;
  expect(Object.keys(opened).sort()).toEqual(["api_key", "iat", "provider"]);
  expect(opened).toMatchObject({ provider: "xai", api_key: typed });
  expect(Math.abs(Number(opened.iat) - Date.now() / 1000)).toBeLessThan(60);
  const write = state.writes.find(
    (w) => w.path === "/providers/xai/credential",
  );
  expect(Object.keys(write!.body as Json).sort()).toEqual([
    "ciphertext_b64",
    "kid",
    "version",
  ]);
  // Nothing the page sent or kept carries the key.
  expect(bodies.some((body) => body.includes(typed))).toBe(false);
  const stored = await page.evaluate(() =>
    JSON.stringify({ ...localStorage, ...sessionStorage }),
  );
  expect(stored).not.toContain(typed);
  await expect(row.getByLabel("xAI API key")).toHaveCount(0);
});

test("a key that can't be one is refused before anything is sent", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models");
  const row = page.locator('[data-provider-key="groq"]');
  await row.getByRole("button", { name: "Add key" }).click();
  await row.getByLabel("Groq API key").fill("has spaces in it");
  await row.getByRole("button", { name: "Save key" }).click();

  await expect(row.getByRole("alert")).toHaveText(
    "A key has no spaces or line breaks.",
  );
  expect(state.writes).toEqual([]);
});

test("a user sees why their choice isn't used, and chooses their own model", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models");
  const answers = page.locator('[data-role="query"]');
  await expect(
    answers.getByText("Your selection isn't available: using the default."),
  ).toBeVisible();
  await expect(
    answers.getByText("openai/gpt-oss-120b can no longer be chosen."),
  ).toBeVisible();

  const planning = page.locator('[data-role="routing"]');
  await expect(planning.getByText("Default", { exact: true })).toBeVisible();
  await planning
    .getByRole("switch", { name: "Choose my own planning model" })
    .click();
  // xAI has no key available: listed, not choosable.
  await expect(
    planning.getByRole("option", { name: "xAI (no API key)" }),
  ).toBeDisabled();
  await planning
    .getByLabel("Planning provider", { exact: true })
    .selectOption("groq");
  await planning
    .getByLabel("Planning model", { exact: true })
    .selectOption("openai/gpt-oss-120b");
  await planning
    .getByLabel("Planning reasoning effort", { exact: true })
    .selectOption("low");
  await planning.getByRole("button", { name: "Use this model" }).click();

  await expect(page.getByText("Planning model saved.")).toBeVisible();
  await expect(planning.getByText("Your choice")).toBeVisible();
  expect(state.writes.at(-1)).toEqual({
    method: "PUT",
    path: "/routing",
    body: {
      provider: "groq",
      model: "openai/gpt-oss-120b",
      temperature: null,
      max_tokens: null,
      reasoning_effort: "low",
      version: 0,
    },
  });

  // Back to the default.
  await planning
    .getByRole("switch", { name: "Choose my own planning model" })
    .click();
  await expect(
    page.getByText("Planning: using the default again."),
  ).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "DELETE",
    path: "/routing",
  });
});

test("without the admin's leave, a user has no Models page to use", async ({
  page,
}) => {
  await mockBackend(page, { overrides: false, apiKeys: false });
  let mineRequested = false;
  page.on("request", (request) => {
    if (request.url().includes("/api/backend/me/settings/llm")) {
      mineRequested = true;
    }
  });

  await page.goto("/settings/general");
  await expect(
    page.getByRole("navigation", { name: "Settings" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Models" })).toHaveCount(0);

  await page.goto("/settings/models");
  await expect(
    page.getByText(
      "Your administrator chooses the models for everyone. There is nothing to set here.",
    ),
  ).toBeVisible();
  expect(mineRequested).toBe(false);
});

test("an admin sets the defaults, a shared key, what users may choose, and revokes a user's key", async ({
  page,
}) => {
  const state = await mockBackend(page, {
    admin: true,
    overrides: false,
    apiKeys: false,
  });
  const bodies = recordBodies(page);
  const typed = "gsk_shared_secret_WXYZ9876";

  await page.goto("/settings/models");
  await expect(
    page.getByRole("heading", { name: "Models", level: 1 }),
  ).toBeVisible();
  // A user's own sections show, disabled with the reason, while their
  // switches are off; nothing in them is loaded.
  await expect(
    page.getByRole("heading", { name: "Your models" }),
  ).toBeVisible();
  await expect(page.getByText("Custom models are turned off.")).toBeVisible();
  await expect(page.getByText("Own API keys are turned off.")).toBeVisible();

  // Default answers model.
  const answers = page.locator('[data-role="query"]');
  await expect(answers.getByText("Deployment setting")).toBeVisible();
  await answers
    .getByLabel("Answers model", { exact: true })
    .selectOption("openai/gpt-oss-120b");
  await answers
    .getByLabel("Answers reasoning effort", { exact: true })
    .selectOption("high");
  await answers.getByRole("button", { name: "Save" }).click();
  await expect(
    page.getByText("Answers model saved. It applies from the next question."),
  ).toBeVisible();
  await expect(answers.getByText("Set here")).toBeVisible();
  expect(
    state.writes.find((w) => w.method === "PUT" && w.path === "")?.body,
  ).toEqual({
    query: {
      provider: "groq",
      model: "openai/gpt-oss-120b",
      temperature: null,
      max_tokens: null,
      reasoning_effort: "high",
      version: 0,
    },
  });

  // Shared key, sent encrypted.
  const groq = page.locator('[data-provider-key="groq"]');
  await expect(
    groq.getByText(
      "Using the key the deployment was started with. A key added here replaces it.",
    ),
  ).toBeVisible();
  await groq.getByRole("button", { name: "Add key" }).click();
  await groq.getByLabel("Groq API key").fill(typed);
  await groq.getByRole("button", { name: "Save key" }).click();
  await expect(groq.getByText("Ends in 9876")).toBeVisible();
  expect(state.opened).toEqual([
    expect.objectContaining({ provider: "groq", api_key: typed }),
  ]);
  expect(bodies.some((body) => body.includes(typed))).toBe(false);

  // Let users choose, from two models only.
  await page
    .getByRole("switch", { name: "Users choose their own models" })
    .click();
  await expect(
    page.getByText("Users choose their own models: on."),
  ).toBeVisible();
  await page.getByRole("switch", { name: "Every model" }).click();
  await page.getByRole("checkbox", { name: "qwen3:8b" }).uncheck();
  await page.getByRole("checkbox", { name: "grok-4.7" }).uncheck();
  await page.getByRole("button", { name: "Save allowed models" }).click();
  await expect(page.getByText("Allowed models saved.")).toBeVisible();
  expect(state.flags["llm.user_overrides_enabled"].value).toBe(true);
  expect(state.flags["llm.user_allowed_models"].value).toEqual({
    groq: ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"],
  });

  // Revoke a user's key: whose, which provider, the last 4; never the key.
  const table = page.getByRole("region", { name: "Users' API keys" });
  await expect(table.getByText("bob@example.com")).toBeVisible();
  await expect(table.getByText("…9f3c")).toBeVisible();
  await table
    .getByRole("button", { name: "Revoke bob@example.com's xAI key" })
    .click();
  await page.getByRole("button", { name: "Revoke", exact: true }).click();
  await expect(page.getByText("Key revoked.")).toBeVisible();
  await expect(page.getByText("No user has added a key.")).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "DELETE",
    path: "/user-keys/user_bob/xai",
  });
});

test("without key storage, every key section shows why keys can't be added", async ({
  page,
}) => {
  await mockBackend(page, { admin: true, storage: false });

  await page.goto("/settings/models");
  const reason =
    "Key storage isn't configured: set LLM_CREDENTIALS_MASTER_KEY.";
  await expect(
    page.getByRole("region", { name: "Shared API keys" }).getByText(reason),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Your API keys" }).getByText(reason),
  ).toBeVisible();
  for (const row of await page.locator("[data-provider-key]").all()) {
    await expect(
      row.getByRole("button", { name: /^(Add|Replace) key$/ }),
    ).toBeDisabled();
  }
  // Test still works: it uses the key the deployment was started with.
  await expect(
    page
      .locator('[data-provider-key="groq"]')
      .first()
      .getByRole("button", { name: "Test" }),
  ).toBeEnabled();
});
