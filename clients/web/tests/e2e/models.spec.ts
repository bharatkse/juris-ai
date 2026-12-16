import { createDecipheriv, createECDH, hkdfSync } from "node:crypto";

import type { Page, Route } from "@playwright/test";

import { expect, test } from "../support/api-guard";

/**
 * Settings → Models against an in-memory backend. The transport key is a
 * real P-256 pair: the page encrypts to the public half (ECIES, as the
 * server expects), and the mock opens what it receives the way
 * credential_crypto.TransportKey does, so the tests see exactly what would
 * reach the server (and that nothing else carries the key).
 */

const server = createECDH("prime256v1");
server.generateKeys();
const point = server.getPublicKey();
const KID = "0123456789abcdef";
const KEY_ENCRYPTION = {
  kid: KID,
  alg: "ECDH-ES+A256GCM",
  public_key_jwk: {
    kty: "EC",
    crv: "P-256",
    x: point.subarray(1, 33).toString("base64url"),
    y: point.subarray(33, 65).toString("base64url"),
    kid: KID,
    alg: "ECDH-ES+A256GCM",
    use: "enc",
  },
};

type Json = Record<string, unknown>;

function openTransport(body: Json): Json {
  const epk = body.epk_jwk as { x: string; y: string };
  const shared = server.computeSecret(
    Buffer.concat([
      Buffer.from([4]),
      Buffer.from(epk.x, "base64url"),
      Buffer.from(epk.y, "base64url"),
    ]),
  );
  const key = Buffer.from(
    hkdfSync(
      "sha256",
      shared,
      "juris-ai/llm-api-key-transport/content",
      "juris-ai/llm-api-key-transport/v1/a256gcm",
      32,
    ),
  );
  const sealed = Buffer.from(String(body.ciphertext), "base64url");
  const decipher = createDecipheriv(
    "aes-256-gcm",
    key,
    Buffer.from(String(body.iv), "base64url"),
  );
  decipher.setAAD(Buffer.from(String(body.kid)));
  decipher.setAuthTag(sealed.subarray(sealed.length - 16));
  const plaintext = Buffer.concat([
    decipher.update(sealed.subarray(0, sealed.length - 16)),
    decipher.final(),
  ]);
  return JSON.parse(plaintext.toString("utf8")) as Json;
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

const LOCAL_HINT =
  "Local models run on your machine and can be slow without a GPU.";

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

/** Every request body the page sent, to check none carries the key. */
function recordBodies(page: Page): string[] {
  const bodies: string[] = [];
  page.on("request", (request) => {
    const body = request.postData();
    if (body) bodies.push(body);
  });
  return bodies;
}

function model(
  id: string,
  name: string,
  status = "ready",
  extra: Json = {},
): Json {
  return { id, model: name, status, is_latest: false, ...extra };
}

async function mockBackend(
  page: Page,
  {
    manager = true,
    overrides = true,
  }: { manager?: boolean; overrides?: boolean } = {},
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
      answer_provider: "local",
      memory: true,
      can_manage_settings: manager,
      llm_user_overrides: overrides,
    }),
  );

  const state = {
    providers: [
      {
        provider: "local",
        label: "Local",
        needs_key: false,
        models_url: "https://ollama.com/library",
        from_env: false,
        last_synced_at: "2026-12-15T09:00:00Z",
        models: [model("lpm_local", "qwen3:8b")],
      },
      {
        provider: "groq",
        label: "Groq",
        needs_key: true,
        models_url: "https://console.groq.com/docs/models",
        key_status: "none",
        from_env: false,
        models: [],
      },
      {
        provider: "xai",
        label: "Grok (xAI)",
        needs_key: true,
        models_url: "https://docs.x.ai/docs/models",
        key_status: "ready",
        api_key_fingerprint: "9f3c",
        updated_at: "2026-12-10T09:00:00Z",
        from_env: false,
        last_synced_at: "2026-12-15T09:00:00Z",
        models: [
          model("lpm_grok", "grok-4.7", "ready", {
            is_latest: true,
            provider_created_at: "2026-11-01T00:00:00Z",
          }),
          model("lpm_fast", "grok-4.20-0309-non-reasoning", "failed", {
            status_detail: "structured_output_unsupported",
          }),
          model("lpm_old", "grok-3", "retired"),
        ],
      },
    ] as Json[],
    defaults: {
      routing: { provider: "local", model: "qwen3:8b", version: 0 },
      query: { provider: "local", model: "qwen3:8b", version: 0 },
    } as Record<string, Json>,
    picks: { routing: null, query: null } as Record<string, string | null>,
    opened: [] as Json[],
    writes: [] as { method: string; path: string; body: unknown }[],
  };

  const provider = (name: string) =>
    state.providers.find((p) => p.provider === name)!;
  const modelsOf = (name: string) => provider(name).models as Json[];
  const usable = (name: string) =>
    name === "local" || provider(name).key_status === "ready";
  const ready = () =>
    state.providers.flatMap((p) =>
      (p.models as Json[])
        .filter((m) => m.status === "ready" && usable(String(p.provider)))
        .map((m) => ({
          id: m.id,
          provider: p.provider,
          model: m.model,
          is_latest: m.is_latest,
        })),
    );
  const LOCAL = { provider: "local", model: "qwen3:8b", model_id: "lpm_local" };

  /** The global default as the resolver would see it now. */
  function resolveDefault(role: string): { effective: Json; reason?: string } {
    const value = state.defaults[role];
    const name = String(value.provider);
    if (name === "local")
      return { effective: { provider: "local", model: value.model } };
    if (!usable(name)) return { effective: LOCAL, reason: "no_key" };
    const found =
      value.model === "latest"
        ? modelsOf(name).find((m) => m.is_latest)
        : modelsOf(name).find(
            (m) => m.model === value.model && m.status === "ready",
          );
    if (!found)
      return {
        effective: LOCAL,
        reason: value.model === "latest" ? "no_ready_model" : "model_not_ready",
      };
    return {
      effective: { provider: name, model: found.model, model_id: found.id },
    };
  }

  function defaults(): Json {
    const one = (role: string) => {
      const resolved = resolveDefault(role);
      return {
        ...state.defaults[role],
        source: state.defaults[role].version ? "db" : "default",
        locked: false,
        effective: resolved.effective,
        fallback_reason: resolved.reason,
      };
    };
    return { routing: one("routing"), query: one("query") };
  }

  function mine(): Json {
    const role = (name: string) => {
      const fallback = resolveDefault(name);
      const def = state.defaults[name];
      const base = {
        default: fallback.effective,
        default_is_latest: def.model === "latest",
      };
      const pick = state.picks[name];
      const picked = ready().find((m) => m.id === pick);
      if (picked)
        return {
          ...base,
          effective: {
            provider: picked.provider,
            model: picked.model,
            model_id: picked.id,
          },
          source: "user",
          picked_model_id: pick,
        };
      return {
        ...base,
        effective: fallback.effective,
        source: fallback.reason ? "fallback" : "global",
        picked_model_id: pick ?? undefined,
        fallback_reason: pick ? "no_key" : fallback.reason,
      };
    };
    return {
      planning: role("routing"),
      answer: role("query"),
      models: ready(),
    };
  }

  await page.route("**/api/backend/settings/llm/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(
      "/api/backend/settings/llm",
      "",
    );
    const method = request.method();
    const body = request.postDataJSON() as Json | null;
    if (method !== "GET") state.writes.push({ method, path, body });

    if (path === "/providers") {
      // A background check finishes between two polls.
      for (const p of state.providers) {
        for (const m of p.models as Json[]) {
          if (m.status === "needs_check") m.status = "ready";
        }
      }
      return fulfillJson(route, state.providers);
    }
    if (path === "/defaults") return fulfillJson(route, defaults());
    const def = path.match(/^\/defaults\/(routing|query)$/);
    if (def && method === "PUT") {
      const current = state.defaults[def[1]];
      state.defaults[def[1]] = {
        provider: body!.provider,
        model: body!.model,
        version: Number(current.version) + 1,
      };
      return fulfillJson(route, defaults());
    }
    const sync = path.match(/^\/providers\/(\w+)\/sync$/);
    if (sync && method === "POST") {
      const p = provider(sync[1]);
      p.last_synced_at = "2026-12-16T10:00:00Z";
      p.last_sync_error = undefined;
      return fulfillJson(route, p);
    }
    const check = path.match(/^\/models\/(\w+)\/check$/);
    if (check && method === "POST") {
      const owner = state.providers.find((p) =>
        (p.models as Json[]).some((m) => m.id === check[1]),
      )!;
      const m = (owner.models as Json[]).find((x) => x.id === check[1])!;
      m.status = "needs_check";
      m.status_detail = undefined;
      return fulfillJson(route, owner);
    }
    if (path === "/key-encryption") return fulfillJson(route, KEY_ENCRYPTION);
    const key = path.match(/^\/keys\/(\w+)$/);
    if (key && method === "PUT") {
      const payload = openTransport(body!);
      state.opened.push(payload);
      const p = provider(key[1]);
      Object.assign(p, {
        key_status: "ready",
        api_key_fingerprint: String(payload.api_key).slice(-4),
        updated_at: "2026-12-15T10:00:00Z",
      });
      // The key set starts a sync: the provider's models appear, unchecked.
      p.last_synced_at = "2026-12-15T10:00:00Z";
      p.models = [
        model("lpm_gpt", "openai/gpt-oss-120b", "needs_check", {
          is_latest: true,
        }),
      ];
      return fulfillJson(route, p);
    }
    return route.fallback();
  });

  await page.route("**/api/backend/me/settings/llm**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(
      "/api/backend/me/settings/llm",
      "",
    );
    const method = request.method();
    const body = request.postDataJSON() as Json | null;
    if (method !== "GET") state.writes.push({ method, path, body });

    if (path === "" && method === "GET") return fulfillJson(route, mine());
    const role = path.match(/^\/roles\/(routing|query)$/);
    if (role && method === "PUT") {
      state.picks[role[1]] = (body!.model_id as string | null) ?? null;
      return fulfillJson(route, mine());
    }
    return route.fallback();
  });

  return state;
}

test("a shared key is sent encrypted, the field is cleared, and its models appear", async ({
  page,
}) => {
  const state = await mockBackend(page);
  const bodies = recordBodies(page);
  const typed = "gsk_shared-secret-ABCD1234";

  await page.goto("/settings/models");
  const groq = page.locator('[data-provider-section="groq"]');
  const row = page.locator('[data-shared-key="groq"]');
  await expect(row.getByText("No key yet.", { exact: false })).toBeVisible();
  await expect(
    groq.getByText("Add a key to see this provider's models."),
  ).toBeVisible();
  await expect(
    groq.getByRole("button", { name: "Refresh models" }),
  ).toBeDisabled();
  await row.getByRole("button", { name: "Add key" }).click();
  const field = row.getByLabel("Groq API key");
  await expect(field).toHaveAttribute("type", "password");
  await field.fill(typed);
  await row.getByRole("button", { name: "Save key" }).click();

  await expect(page.getByText("Groq key saved.")).toBeVisible();
  await expect(row.getByText("Ends in 1234")).toBeVisible();
  // The server got exactly provider, key and a fresh iat, nothing more.
  expect(state.opened).toHaveLength(1);
  const opened = state.opened[0];
  expect(Object.keys(opened).sort()).toEqual(["api_key", "iat", "provider"]);
  expect(opened).toMatchObject({ provider: "groq", api_key: typed });
  expect(Math.abs(Number(opened.iat) - Date.now() / 1000)).toBeLessThan(60);
  const write = state.writes.find((w) => w.path === "/keys/groq");
  expect(Object.keys(write!.body as Json).sort()).toEqual([
    "ciphertext",
    "epk_jwk",
    "iv",
    "kid",
  ]);
  // Nothing the page sent or kept carries the key.
  expect(bodies.some((body) => body.includes(typed))).toBe(false);
  const stored = await page.evaluate(() =>
    JSON.stringify({ ...localStorage, ...sessionStorage }),
  );
  expect(stored).not.toContain(typed);
  await expect(row.getByLabel("Groq API key")).toHaveCount(0);

  // The provider's models arrive, are checked in the background, and the
  // page polls until they are ready.
  const gpt = groq.locator('[data-model="openai/gpt-oss-120b"]');
  await expect(gpt.getByText("Ready")).toBeVisible({ timeout: 15_000 });
  await expect(gpt.getByText("Latest")).toBeVisible();
});

test("a key that can't be one is refused before anything is sent", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models");
  const row = page.locator('[data-shared-key="groq"]');
  await row.getByRole("button", { name: "Add key" }).click();
  await row.getByLabel("Groq API key").fill("has spaces in it");
  await row.getByRole("button", { name: "Save key" }).click();

  await expect(row.getByRole("alert")).toHaveText(
    "A key has no spaces or line breaks.",
  );
  expect(state.writes.filter((w) => w.path.startsWith("/keys"))).toHaveLength(
    0,
  );
});

test("a provider's models: status, why a check failed, refresh and re-check", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models");
  const xai = page.locator('[data-provider-section="xai"]');
  await expect(
    xai.locator('[data-model="grok-4.7"]').getByText("Latest"),
  ).toBeVisible();
  const fast = xai.locator('[data-model="grok-4.20-0309-non-reasoning"]');
  await expect(fast.getByText("Check failed")).toBeVisible();
  await expect(
    fast.getByText(
      "This model can't give the structured replies planning and answers need.",
    ),
  ).toBeVisible();
  const old = xai.locator('[data-model="grok-3"]');
  await expect(old.getByText("Retired")).toBeVisible();
  await expect(old.getByRole("button", { name: "Re-check" })).toHaveCount(0);
  // Nothing to type: models come from the provider.
  await expect(page.getByRole("button", { name: /Add model/ })).toHaveCount(0);

  await xai.getByRole("button", { name: "Refresh models" }).click();
  await expect(xai.getByText(/Model list fetched/)).toBeVisible();
  expect(state.writes).toContainEqual({
    method: "POST",
    path: "/providers/xai/sync",
    body: null,
  });

  await fast.getByRole("button", { name: "Re-check" }).click();
  expect(state.writes.some((w) => w.path === "/models/lpm_fast/check")).toBe(
    true,
  );
  await expect(fast.getByText("Ready")).toBeVisible({ timeout: 15_000 });
});

test("a failed model-list fetch says why and keeps the models", async ({
  page,
}) => {
  const state = await mockBackend(page);
  Object.assign(state.providers[2], { last_sync_error: "rate_limited" });

  await page.goto("/settings/models");
  const xai = page.locator('[data-provider-section="xai"]');
  await expect(
    xai.getByText(/failed: The provider is limiting requests/),
  ).toBeVisible();
  await expect(xai.locator('[data-model="grok-4.7"]')).toBeVisible();
});

test("an admin sets the answers default to the provider's latest model", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models");
  const row = page.locator('[data-default-role="query"]');
  const providerSelect = row.getByRole("combobox", {
    name: "Answers default provider",
  });
  await expect(
    providerSelect.getByRole("option", { name: "Groq (no key)" }),
  ).toBeDisabled();
  await providerSelect.selectOption("xai");
  const modelSelect = row.getByRole("combobox", {
    name: "Answers default model",
  });
  await expect(modelSelect).toHaveValue("latest");
  await row.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText("Answers default saved.")).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "PUT",
    path: "/defaults/query",
    body: { provider: "xai", model: "latest" },
  });
  await expect(row.getByText("Now: Grok (xAI) · grok-4.7")).toBeVisible();
  // A user following the default sees it named as latest.
  await expect(
    page
      .getByRole("combobox", { name: "Answers", exact: true })
      .getByRole("option", { name: "Default: Grok (xAI) · grok-4.7 (latest)" }),
  ).toHaveCount(1);
});

test("a user picks a ready model for answers", async ({ page }) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models");
  const answers = page.getByRole("combobox", { name: "Answers", exact: true });
  await expect(answers).toHaveValue("");
  await expect(page.getByText(LOCAL_HINT)).toHaveCount(2);
  // Only ready models are offered: not the failed one, not the retired one.
  await expect(answers.getByRole("option")).toHaveText([
    "Default: Local · qwen3:8b",
    "Local · qwen3:8b",
    "Grok (xAI) · grok-4.7 · Latest",
  ]);

  await answers.selectOption({ label: "Grok (xAI) · grok-4.7 · Latest" });
  await expect(
    page.getByText("Answers model saved. It applies from your next question."),
  ).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "PUT",
    path: "/roles/query",
    body: { model_id: "lpm_grok" },
  });
  // Planning still runs locally; answers no longer do.
  await expect(page.getByText(LOCAL_HINT)).toHaveCount(1);

  await answers.selectOption({ label: "Default: Local · qwen3:8b" });
  await expect
    .poll(() => state.writes.at(-1)?.body)
    .toEqual({
      model_id: null,
    });
});

test("a pick that can't be used shows why, and what runs instead", async ({
  page,
}) => {
  const state = await mockBackend(page);
  state.picks.query = "lpm_gone";

  await page.goto("/settings/models");
  const answers = page.getByRole("combobox", { name: "Answers", exact: true });
  await expect(answers).toHaveValue("lpm_gone");
  await expect(
    page.getByText(
      "Your pick can't be used now: its provider has no API key. Local · qwen3:8b is used instead.",
    ),
  ).toBeVisible();
});

test("a user who can't manage settings sees their picks only", async ({
  page,
}) => {
  await mockBackend(page, { manager: false });
  let adminRequested = false;
  page.on("request", (request) => {
    if (/\/api\/backend\/settings\/llm\//.test(request.url())) {
      adminRequested = true;
    }
  });

  await page.goto("/settings/models");
  await expect(
    page.getByRole("combobox", { name: "Planning", exact: true }),
  ).toBeVisible();
  await expect(page.locator("[data-provider-section]")).toHaveCount(0);
  await expect(page.locator("[data-default-role]")).toHaveCount(0);
  expect(adminRequested).toBe(false);
});

test("with users' picks off, an admin still sets defaults and keys", async ({
  page,
}) => {
  await mockBackend(page, { overrides: false });
  let mineRequested = false;
  page.on("request", (request) => {
    if (request.url().includes("/api/backend/me/settings/llm")) {
      mineRequested = true;
    }
  });

  await page.goto("/settings/models");
  await expect(page.locator('[data-default-role="routing"]')).toBeVisible();
  await expect(page.locator('[data-shared-key="groq"]')).toBeVisible();
  await expect(page.getByRole("heading", { name: "Your models" })).toHaveCount(
    0,
  );
  expect(mineRequested).toBe(false);
});

test("without the admin's leave, a user has no Models page to use", async ({
  page,
}) => {
  await mockBackend(page, { manager: false, overrides: false });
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
