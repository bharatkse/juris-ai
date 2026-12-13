/**
 * Projects were renamed Matters (routes `/projects` -> `/matters`). Paths
 * stored before the rename (last workspace route, login `?next=`) still
 * point at `/projects`; map them to the new route.
 */
export function renameLegacyMatterPath(path: string): string {
  return path.replace(/^\/projects(?=$|[/?#])/u, "/matters");
}
