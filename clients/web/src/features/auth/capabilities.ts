import { roleFlags } from "@/config/feature-backends";

export interface Capabilities {
  admin: boolean;
  permissions: boolean;
  /** Runtime settings page; comes from GET /capabilities, never a client flag. */
  manageSettings?: boolean;
  /** Users may choose their own models (GET /capabilities). */
  llmUserOverrides?: boolean;
}

export function defaultCapabilities(): Capabilities {
  return {
    admin: roleFlags.admin,
    permissions: roleFlags.permissions,
    manageSettings: false,
    llmUserOverrides: false,
  };
}
