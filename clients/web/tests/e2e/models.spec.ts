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

const LOCAL_HINT = "Can be slow without a GPU.";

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
  return {
    id,
    model: name,
    label: name,
    roles: ["routing", "query"],
    status,
    is_latest: false,
    ...extra,
  };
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
      conversation_purge_days: 30,
    }),
  );

  const state = {
    providers: [
      {
        provider: "local",
        label: "Local",
        needs_key: false,
        hint: LOCAL_HINT,
        supports_latest: false,
        models_url: "https://ollama.com/library",
        from_env: false,
        last_synced_at: "2026-12-15T09:00:00Z",
        models: [model("lpm_local", "qwen3:8b")],
      },
      {
        provider: "groq",
        label: "Groq",
        needs_key: true,
        supports_latest: true,
        models_url: "https://console.groq.com/docs/models",
        key_status: "none",
        from_env: false,
        models: [],
      },
      {
        provider: "xai",
        label: "Grok (xAI)",
        needs_key: true,
        supports_latest: true,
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
    efforts: { routing: null, query: null } as Record<string, string | null>,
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
          label: m.label,
          roles: m.roles,
          is_latest: m.is_latest,
          // What the picker shows: price, context, efforts, the cost flag.
          info: (m.info ?? {}) as Json,
        })),
    );
  const anyModel = (id: string | null) =>
    id === null
      ? undefined
      : state.providers
          .flatMap((p) =>
            (p.models as Json[]).map((m) => ({
              provider: p.provider,
              model: m.model,
              model_id: m.id,
            })),
          )
          .find((m) => m.model_id === id);

  /** A provider as GET /providers returns it: with its counts. */
  function view(p: Json): Json {
    const models = p.models as Json[];
    return {
      ...p,
      ready_count: models.filter((m) => m.status === "ready").length,
      unavailable: models
        .filter((m) => m.status === "needs_check" || m.status === "failed")
        .map((m) => ({
          id: m.id,
          model: m.model,
          status: m.status,
          status_detail: m.status_detail,
        })),
    };
  }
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
      const pick = overrides ? state.picks[name] : null;
      const usableModel = ready().find((m) => m.id === pick);
      const found = anyModel(pick);
      const picked = found
        ? { ...found, reasoning_effort: state.efforts[name] }
        : found;
      if (usableModel)
        return {
          ...base,
          effective: {
            provider: usableModel.provider,
            model: usableModel.model,
            model_id: usableModel.id,
          },
          source: "user",
          picked,
        };
      return {
        ...base,
        effective: fallback.effective,
        source: fallback.reason ? "fallback" : "global",
        picked,
        fallback_reason: pick ? "model_not_ready" : fallback.reason,
      };
    };
    const byProvider: Record<string, Json[]> = {};
    if (overrides)
      for (const p of state.providers)
        byProvider[String(p.provider)] = ready()
          .filter((m) => m.provider === p.provider)
          .map((m) => ({
            id: m.id,
            model: m.model,
            label: m.label,
            roles: m.roles,
            supports_structured_output: true,
            is_latest: m.is_latest,
            selectable: true,
            reasoning_efforts: [],
            ...m.info,
          }));
    return {
      overrides_enabled: overrides,
      planning: role("routing"),
      answer: role("query"),
      providers: state.providers.map((p) => ({
        provider: p.provider,
        label: p.label,
        usable: usable(String(p.provider)),
        unavailable_reason: usable(String(p.provider))
          ? null
          : p.key_status === "invalid"
            ? "key_invalid"
            : "no_key",
        key_entry: p.key_entry ?? true,
        key_env: p.key_env,
        hint: p.hint,
        supports_latest: p.supports_latest,
      })),
      models_by_provider: byProvider,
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
      return fulfillJson(route, state.providers.map(view));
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
      return fulfillJson(route, view(p));
    }
    const check = path.match(/^\/models\/(\w+)\/check$/);
    if (check && method === "POST") {
      const owner = state.providers.find((p) =>
        (p.models as Json[]).some((m) => m.id === check[1]),
      )!;
      const m = (owner.models as Json[]).find((x) => x.id === check[1])!;
      m.status = "needs_check";
      m.status_detail = undefined;
      return fulfillJson(route, view(owner));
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
      return fulfillJson(route, view(p));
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
      if (!overrides)
        return route.fulfill({
          status: 403,
          contentType: "application/json",
          body: JSON.stringify({
            success: false,
            error: { code: "LLM_USER_SETTINGS_DISABLED", message: "off" },
          }),
        });
      state.picks[role[1]] = (body!.model_id as string | null) ?? null;
      state.efforts[role[1]] =
        (body!.reasoning_effort as string | null) ?? null;
      return fulfillJson(route, mine());
    }
    return route.fallback();
  });

  return state;
}

// -- API keys ---------------------------------------------------------------------

test("a key is added from its row: sent encrypted, the field cleared, its models counted", async ({
  page,
}) => {
  const state = await mockBackend(page);
  const bodies = recordBodies(page);
  const typed = "gsk_shared-secret-ABCD1234";

  await page.goto("/settings/models?tab=keys");
  const row = page.locator('[data-key-row="groq"]');
  await expect(row.getByText("No key")).toBeVisible();
  await expect(row.getByRole("button", { name: "Refresh models" })).toHaveCount(
    0,
  );
  await row.getByRole("button", { name: "Add key" }).click();
  const field = row.getByLabel("Groq API key");
  await expect(field).toHaveAttribute("type", "password");
  await field.fill(typed);
  await row.getByRole("button", { name: "Save", exact: true }).click();

  await expect(page.getByText("Groq key saved.")).toBeVisible();
  await expect(row.getByText("••••1234")).toBeVisible();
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

  // Its model is checked in the background; the page polls until it is ready.
  await expect(row.getByText(/^1 model · synced/)).toBeVisible({
    timeout: 15_000,
  });

  // Refresh from the same row.
  await row.getByRole("button", { name: "Refresh models" }).click();
  await expect
    .poll(() => state.writes.at(-1))
    .toEqual({ method: "POST", path: "/providers/groq/sync", body: null });
});

test("a key that can't be one is refused before anything is sent", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models?tab=keys");
  const row = page.locator('[data-key-row="groq"]');
  await row.getByRole("button", { name: "Add key" }).click();
  await row.getByLabel("Groq API key").fill("has spaces in it");
  await row.getByRole("button", { name: "Save", exact: true }).click();

  await expect(row.getByRole("alert")).toHaveText(
    "A key has no spaces or line breaks.",
  );
  expect(state.writes.filter((w) => w.path.startsWith("/keys"))).toHaveLength(
    0,
  );
});

test("a key row counts ready models and lists the unavailable ones to re-check", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models?tab=keys");
  const row = page.locator('[data-key-row="xai"]');
  await expect(row.getByText("••••9f3c")).toBeVisible();
  await expect(row.getByText(/^1 model · synced/)).toBeVisible();
  // No model tables: the retired one isn't mentioned at all.
  await expect(row.getByText("grok-3")).toHaveCount(0);
  await row.getByText("+1 unavailable").click();
  const fast = row.locator('[data-model="grok-4.20-0309-non-reasoning"]');
  await expect(fast.getByText("no structured output")).toBeVisible();

  await fast.getByRole("button", { name: "Re-check" }).click();
  await expect
    .poll(() => state.writes.some((w) => w.path === "/models/lpm_fast/check"))
    .toBe(true);
  await expect(row.getByText(/^2 models · synced/)).toBeVisible({
    timeout: 15_000,
  });
  await expect(row.getByText(/unavailable/)).toHaveCount(0);
});

test("a failed sync and an unreadable key say so on the row", async ({
  page,
}) => {
  const state = await mockBackend(page);
  Object.assign(state.providers[2], {
    last_sync_error: "rate_limited",
    key_status: "invalid",
    api_key_fingerprint: null,
  });

  await page.goto("/settings/models?tab=keys");
  const row = page.locator('[data-key-row="xai"]');
  await expect(row.getByText("Key invalid · Re-enter key")).toBeVisible();
  await expect(row.getByRole("button", { name: "Re-enter" })).toBeVisible();
  await expect(row.getByText(/^Sync failed .*: rate limited$/)).toBeVisible();
});

// -- default for everyone ----------------------------------------------------------

test("a manager sets the default for everyone to Grok (xAI) · Latest (auto)", async ({
  page,
}) => {
  const state = await mockBackend(page);

  await page.goto("/settings/models?tab=defaults");
  const row = page.locator('[data-role-row="default-query"]');
  const provider = row.getByRole("combobox", {
    name: "Answer model: provider",
  });
  await expect(provider.getByRole("option")).toHaveText([
    "Local",
    "Groq (no key)",
    "Grok (xAI)",
  ]);
  await expect(
    provider.getByRole("option", { name: "Groq (no key)" }),
  ).toBeDisabled();
  await provider.selectOption("xai");
  const model = row.getByRole("combobox", { name: "Answer model: model" });
  await expect(model).toHaveValue("");
  await model.selectOption({ label: "Latest (auto)" });

  await expect(page.getByText("Answer model default saved.")).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "PUT",
    path: "/defaults/query",
    body: { provider: "xai", model: "latest" },
  });
  await expect(row.getByText("Now: grok-4.7")).toBeVisible();
  // A user following the default sees it named as latest.
  await page.getByRole("tab", { name: "My models" }).click();
  await expect(
    page
      .locator('[data-role-row="query"]')
      .getByText("Default: Grok (xAI) · grok-4.7 (latest)"),
  ).toBeVisible();
});

// -- my models ---------------------------------------------------------------------

test("a user picks Groq, then a model; it is saved and used, then back to Default", async ({
  page,
}) => {
  const state = await mockBackend(page, { manager: false });
  Object.assign(state.providers[1], {
    key_status: "ready",
    api_key_fingerprint: "a1b2",
    models: [
      model("lpm_gpt", "openai/gpt-oss-120b", "ready", {
        is_latest: true,
        provider_created_at: "2026-08-01T00:00:00Z",
      }),
      model("lpm_gpt20", "openai/gpt-oss-20b", "ready", {
        provider_created_at: "2026-07-01T00:00:00Z",
      }),
      model("lpm_new", "groq/unchecked", "needs_check"),
    ],
  });

  await page.goto("/settings/models");
  const row = page.locator('[data-role-row="query"]');
  const provider = row.getByRole("combobox", {
    name: "Answer model: provider",
  });
  const model_ = row.getByRole("combobox", { name: "Answer model: model" });
  await expect(provider).toHaveValue("default");
  await expect(model_).toHaveCount(0);
  await expect(page.getByText(LOCAL_HINT)).toHaveCount(2);

  await provider.selectOption("groq");
  // Ready models only, newest first.
  await expect(model_.getByRole("option")).toHaveText([
    "Choose a model",
    "openai/gpt-oss-120b · Latest",
    "openai/gpt-oss-20b",
  ]);
  await model_.selectOption({ label: "openai/gpt-oss-120b · Latest" });
  await expect(
    page.getByText("Answer model saved. It applies from your next question."),
  ).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "PUT",
    path: "/roles/query",
    body: { model_id: "lpm_gpt" },
  });

  // What the server now runs the role with: the pick, nothing falls back.
  await page.reload();
  await expect(provider).toHaveValue("groq");
  await expect(model_).toHaveValue("lpm_gpt");
  await expect(row.getByText(/^Using /)).toHaveCount(0);
  await expect(page.getByText(LOCAL_HINT)).toHaveCount(1);

  await provider.selectOption("default");
  await expect(model_).toHaveCount(0);
  await expect
    .poll(() => state.writes.at(-1)?.body)
    .toEqual({ model_id: null, reasoning_effort: null });
});

test("the composer picks the answer model, the same choice as Settings", async ({
  page,
}) => {
  const state = await mockBackend(page, { manager: false });
  Object.assign(state.providers[1], {
    key_status: "ready",
    api_key_fingerprint: "a1b2",
    models: [
      model("lpm_gpt", "openai/gpt-oss-120b", "ready", { is_latest: true }),
    ],
  });
  await page.route("**/api/backend/me/usage", (route) =>
    fulfillJson(route, {
      daily: { used: 0, resets_at: "2099-01-01T00:00:00Z" },
      weekly: { used: 0, resets_at: "2099-01-05T00:00:00Z" },
      today_queries: [],
      today_query_count: 0,
    }),
  );

  await page.goto("/app");
  const picker = page.getByRole("combobox", { name: "Answer model" });
  await expect(picker).toHaveValue("default");
  // One group per provider with a usable key and ready models.
  await expect(picker.locator('optgroup[label="Groq"] option')).toHaveText([
    "openai/gpt-oss-120b · Latest",
  ]);
  await picker.selectOption({ label: "openai/gpt-oss-120b · Latest" });
  await expect(
    page.getByText("Answer model saved. It applies from your next question."),
  ).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "PUT",
    path: "/roles/query",
    body: { model_id: "lpm_gpt", reasoning_effort: null },
  });
  await expect(picker).toHaveValue("lpm_gpt");
});

test("without the admin's leave, the composer has no model picker", async ({
  page,
}) => {
  await mockBackend(page, { manager: false, overrides: false });
  await page.route("**/api/backend/me/usage", (route) =>
    fulfillJson(route, {
      daily: { used: 0, resets_at: "2099-01-01T00:00:00Z" },
      weekly: { used: 0, resets_at: "2099-01-05T00:00:00Z" },
      today_queries: [],
      today_query_count: 0,
    }),
  );
  await page.goto("/app");
  await expect(page.getByLabel("Legal question")).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Answer model" }),
  ).toHaveCount(0);
});

test("a pick that is no longer ready is shown as unavailable, with what runs instead", async ({
  page,
}) => {
  const state = await mockBackend(page, { manager: false });
  state.picks.query = "lpm_fast";

  await page.goto("/settings/models");
  const row = page.locator('[data-role-row="query"]');
  await expect(
    row.getByRole("combobox", { name: "Answer model: provider" }),
  ).toHaveValue("xai");
  const model_ = row.getByRole("combobox", { name: "Answer model: model" });
  await expect(model_).toHaveValue("lpm_fast");
  await expect(
    model_.getByRole("option", {
      name: "grok-4.20-0309-non-reasoning (unavailable)",
    }),
  ).toBeDisabled();
  await expect(
    row.getByText(
      "Using Local · qwen3:8b: your pick can't be used (it isn't ready to use).",
    ),
  ).toBeVisible();
});

// -- who sees what -------------------------------------------------------------------

test("a user who can't manage settings sees their models only", async ({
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
    page.getByRole("combobox", { name: "Planning model: provider" }),
  ).toBeVisible();
  await expect(page.locator("[data-key-row]")).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Default for everyone" }),
  ).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "API keys" })).toHaveCount(0);
  expect(adminRequested).toBe(false);
});

test("with users' picks off, an admin sees the defaults and still sets them and keys", async ({
  page,
}) => {
  await mockBackend(page, { overrides: false });

  await page.goto("/settings/models");
  const mine = page.getByRole("region", { name: "My models" });
  await expect(
    mine.getByText("Your administrator chooses the models."),
  ).toBeVisible();
  await expect(mine.getByRole("combobox")).toHaveCount(0);
  await page.getByRole("tab", { name: "Defaults" }).click();
  await expect(page.locator('[data-role-row="default-routing"]')).toBeVisible();
  await page.getByRole("tab", { name: "API keys" }).click();
  await expect(page.locator('[data-key-row="groq"]')).toBeVisible();
});

test("without the admin's leave, a user has no Models link, and the page names the defaults", async ({
  page,
}) => {
  await mockBackend(page, { manager: false, overrides: false });

  await page.goto("/settings/general");
  await expect(
    page.getByRole("navigation", { name: "Settings" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Models" })).toHaveCount(0);

  await page.goto("/settings/models");
  await expect(
    page.getByText("Your administrator chooses the models."),
  ).toBeVisible();
  await expect(page.getByRole("combobox")).toHaveCount(0);
});

// -- Anthropic ---------------------------------------------------------------------

const CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"];

function anthropic(keyStatus: "none" | "ready"): Json {
  return {
    provider: "anthropic",
    label: "Anthropic",
    needs_key: true,
    supports_latest: true,
    key_entry: false,
    key_env: "ANTHROPIC_API_KEY",
    models_url: "https://platform.claude.com/docs/en/about-claude/models",
    key_status: keyStatus,
    from_env: keyStatus === "ready",
    // The server lists no models for a provider without its key.
    models:
      keyStatus === "ready"
        ? [
            model("lpm_sonnet", "claude-sonnet-5-6", "ready", {
              info: {
                context_window: 1_000_000,
                input_price_per_mtok: 2,
                output_price_per_mtok: 10,
                reasoning_efforts: CLAUDE_EFFORTS,
                default_reasoning_effort: "low",
              },
            }),
            model("lpm_opus", "claude-opus-5-6", "ready", {
              info: {
                selectable: false,
                context_window: 1_000_000,
                input_price_per_mtok: 4,
                output_price_per_mtok: 20,
                reasoning_efforts: CLAUDE_EFFORTS,
                default_reasoning_effort: "low",
              },
            }),
          ]
        : [],
  };
}

test("without the server's key, Anthropic is listed but can't be picked", async ({
  page,
}) => {
  const state = await mockBackend(page);
  state.providers.push(anthropic("none"));

  await page.goto("/settings/models");
  const provider = page
    .locator('[data-role-row="query"]')
    .getByRole("combobox", { name: "Answer model: provider" });
  await expect(
    provider.getByRole("option", {
      name: "Anthropic (API key not configured)",
    }),
  ).toBeDisabled();
  // No key entry for it: the key stays on the server.
  await page.getByRole("tab", { name: "API keys" }).click();
  const keyRow = page.locator('[data-key-row="anthropic"]');
  await expect(keyRow.getByText("API key not configured")).toBeVisible();
  await expect(
    keyRow.getByText("Set on the server: ANTHROPIC_API_KEY. Not entered here."),
  ).toBeVisible();
  await expect(keyRow.getByRole("button", { name: "Add key" })).toHaveCount(0);
});

test("a user picks Claude Sonnet, then a reasoning effort; both are saved", async ({
  page,
}) => {
  const state = await mockBackend(page, { manager: false });
  state.providers.push(anthropic("ready"));

  await page.goto("/settings/models");
  const row = page.locator('[data-role-row="query"]');
  const provider = row.getByRole("combobox", {
    name: "Answer model: provider",
  });
  const model_ = row.getByRole("combobox", { name: "Answer model: model" });
  const effort = row.getByRole("combobox", {
    name: "Answer model: reasoning effort",
  });

  await provider.selectOption("anthropic");
  await expect(model_.getByRole("option")).toHaveText([
    "Choose a model",
    "claude-sonnet-5-6 · 1M context · $2 / $10 per 1M tokens",
    "claude-opus-5-6 · 1M context · $4 / $20 per 1M tokens (not enabled)",
  ]);
  await expect(
    model_.getByRole("option", { name: /claude-opus-5-6/ }),
  ).toBeDisabled();
  await expect(effort).toHaveCount(0);

  await model_.selectOption("lpm_sonnet");
  await expect(
    page.getByText("Answer model saved. It applies from your next question."),
  ).toBeVisible();
  expect(state.writes.at(-1)).toMatchObject({
    method: "PUT",
    path: "/roles/query",
    body: { model_id: "lpm_sonnet", reasoning_effort: null },
  });

  await expect(effort).toHaveValue("");
  await expect(effort.getByRole("option")).toHaveText([
    "Auto (low)",
    "Low",
    "Medium",
    "High",
    "Extra high",
    "Max",
  ]);
  await effort.selectOption("high");
  await expect
    .poll(() => state.writes.at(-1)?.body)
    .toEqual({ model_id: "lpm_sonnet", reasoning_effort: "high" });

  await page.reload();
  await expect(model_).toHaveValue("lpm_sonnet");
  await expect(effort).toHaveValue("high");
});
