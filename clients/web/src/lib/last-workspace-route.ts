import { renameLegacyMatterPath } from "@/lib/legacy-routes";

/**
 * The last workspace route this tab visited, so Settings → "Back to chat"
 * returns there. Per tab (sessionStorage); storage errors (private mode,
 * quota, disabled storage) fall back to the default.
 */
export const LAST_WORKSPACE_ROUTE_KEY = "juris:last-workspace-route";
export const DEFAULT_WORKSPACE_ROUTE = "/app";

const WORKSPACE_PREFIXES = [
  "/app",
  "/dashboard",
  "/library",
  "/documents",
  "/matters",
];

export function isWorkspaceRoute(path: string): boolean {
  if (!path.startsWith("/") || path.startsWith("//") || path.includes("\\")) {
    return false;
  }
  const pathname = path.split(/[?#]/)[0] ?? "";
  return WORKSPACE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

export function rememberWorkspaceRoute(path: string): void {
  if (!isWorkspaceRoute(path)) return;
  try {
    globalThis.sessionStorage?.setItem(LAST_WORKSPACE_ROUTE_KEY, path);
  } catch {
    // Storage unavailable: "Back to chat" uses the default.
  }
}

export function readWorkspaceRoute(): string {
  try {
    const raw = globalThis.sessionStorage?.getItem(LAST_WORKSPACE_ROUTE_KEY);
    const stored = raw ? renameLegacyMatterPath(raw) : raw;
    return stored && isWorkspaceRoute(stored) ? stored : DEFAULT_WORKSPACE_ROUTE;
  } catch {
    return DEFAULT_WORKSPACE_ROUTE;
  }
}
