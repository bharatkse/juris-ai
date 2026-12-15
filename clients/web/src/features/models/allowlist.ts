import type { ProviderModels, RoleProvider } from "./api";

/**
 * `llm.user_allowed_models`: the models users may choose, per provider;
 * null: every model a role can use.
 */
export type Allowlist = Partial<Record<RoleProvider, string[]>> | null;

export function isAllowlist(value: unknown): value is Exclude<Allowlist, null> {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.values(value).every(
      (models) =>
        Array.isArray(models) &&
        models.every((model) => typeof model === "string"),
    )
  );
}

export function allowed(
  list: Allowlist,
  provider: RoleProvider,
  model: string,
): boolean {
  return list === null || (list[provider]?.includes(model) ?? false);
}

/** The list with one model switched on or off. */
export function toggled(
  list: Exclude<Allowlist, null>,
  provider: RoleProvider,
  model: string,
  on: boolean,
): Exclude<Allowlist, null> {
  const current = list[provider] ?? [];
  const models = on
    ? current.includes(model)
      ? current
      : [...current, model]
    : current.filter((entry) => entry !== model);
  return { ...list, [provider]: models };
}

/**
 * What is saved: only models a role can use (the catalog the page shows),
 * in catalog order, and no provider with none.
 */
export function normalized(
  list: Exclude<Allowlist, null>,
  catalog: readonly ProviderModels[],
): Exclude<Allowlist, null> {
  const result: Exclude<Allowlist, null> = {};
  for (const entry of catalog) {
    const chosen = entry.models
      .map((model) => model.id)
      .filter((id) => list[entry.provider]?.includes(id));
    if (chosen.length > 0) result[entry.provider] = chosen;
  }
  return result;
}

/** Every catalog model: where switching "every model" off starts from. */
export function everything(
  catalog: readonly ProviderModels[],
): Exclude<Allowlist, null> {
  return normalized(
    Object.fromEntries(
      catalog.map((entry) => [
        entry.provider,
        entry.models.map((model) => model.id),
      ]),
    ),
    catalog,
  );
}

export function countAllowed(list: Exclude<Allowlist, null>): number {
  return Object.values(list).reduce(
    (total, models) => total + (models?.length ?? 0),
    0,
  );
}
