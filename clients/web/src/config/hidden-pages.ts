/**
 * Settings pages that have no working backend yet. They are left out of the
 * settings nav and the profile menu, and middleware answers their paths with
 * a 404 (a page's own notFound() would come too late: the root loading.tsx
 * has already streamed a 200). Remove an id here to bring its page back.
 *
 * Kept apart from navigation.ts so middleware doesn't pull in the icons.
 */
export const HIDDEN_SETTINGS_PAGE_IDS = [
  "notifications",
  "integrations",
  "permissions",
  "api-keys",
] as const;

/** The settings path for a hidden page, or a page below it. */
export function isHiddenSettingsPath(pathname: string): boolean {
  return HIDDEN_SETTINGS_PAGE_IDS.some(
    (id) => pathname === `/settings/${id}` || pathname.startsWith(`/settings/${id}/`),
  );
}

/** A path with no page: rewriting to it renders not-found with HTTP 404. */
export const NOT_FOUND_PATH = "/__not-found";
