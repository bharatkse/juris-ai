/**
 * Renamed routes: Projects became Matters (`/projects` -> `/matters`) and
 * Dashboard became Chambers (`/dashboard` -> `/chambers`). Paths stored
 * before a rename (last workspace route, login `?next=`) still point at the
 * old route; map them to the new one. next.config.mjs redirects the URLs.
 */
const RENAMED: ReadonlyArray<readonly [RegExp, string]> = [
  [/^\/projects(?=$|[/?#])/u, "/matters"],
  [/^\/dashboard(?=$|[/?#])/u, "/chambers"],
];

export function renameLegacyPath(path: string): string {
  return RENAMED.reduce((current, [from, to]) => current.replace(from, to), path);
}
