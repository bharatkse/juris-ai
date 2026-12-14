"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SettingRow, SettingsSection } from "@/components/ui/setting-row";
import { Switch } from "@/components/ui/switch";
import { getApiKeyRepository } from "@/features/api-keys/repository";
import { useCurrentUser } from "@/features/auth/use-current-user";
import { getBackendHealth } from "@/features/health/api";
import { getIntegrationRepository } from "@/features/integrations/repository";
import {
  usePreferences,
  useSavePreferences,
} from "@/features/preferences/queries";
import { useQuery } from "@tanstack/react-query";

export function NotificationsPage() {
  const prefs = usePreferences();
  const save = useSavePreferences();
  if (!prefs.data) return null;
  return (
    <SettingsSection level={1}
      title="Notifications"
      description="Choose which alerts you get."
    >
      <SettingRow label="Product updates">
        <Switch
          checked={prefs.data.notifications.product}
          label="Product updates"
          onCheckedChange={(checked) =>
            void save.mutateAsync({
              ...prefs.data!,
              notifications: { ...prefs.data!.notifications, product: checked },
            })
          }
        />
      </SettingRow>
      <SettingRow label="Approval requests">
        <Switch
          checked={prefs.data.notifications.approvals}
          label="Approval requests"
          onCheckedChange={(checked) =>
            void save.mutateAsync({
              ...prefs.data!,
              notifications: {
                ...prefs.data!.notifications,
                approvals: checked,
              },
            })
          }
        />
      </SettingRow>
    </SettingsSection>
  );
}

export function IntegrationsPage() {
  const user = useCurrentUser();
  const repo = user.data?.id ? getIntegrationRepository(user.data.id) : null;
  const list = useQuery({
    queryKey: ["integrations"],
    queryFn: () => repo!.list(),
    enabled: Boolean(repo),
  });
  return (
    <SettingsSection level={1}
      title="Integrations"
      description="Connect other tools to Juris AI."
    >
      {list.data && list.data.length === 0 ? (
        <p className="py-6 text-body text-muted-foreground">
          No connectors yet. Saved connectors will appear here.
        </p>
      ) : (
        (list.data ?? []).map((item) => (
          <SettingRow key={item.id} label={item.name} description={item.kind}>
            <Switch
              checked={item.enabled}
              label={`Enable ${item.name}`}
              onCheckedChange={(checked) =>
                repo && void repo.setEnabled(item.id, checked)
              }
            />
          </SettingRow>
        ))
      )}
    </SettingsSection>
  );
}

export function PermissionsPage() {
  return (
    <SettingsSection level={1}
      title="Permissions"
      description="Role assignments stay on the server. The app reads what your role allows, but cannot change it."
    >
      <p className="py-6 text-body text-muted-foreground">
        Ask your administrator to change your role.
      </p>
    </SettingsSection>
  );
}

export function PrivacyPage() {
  return (
    <SettingsSection level={1}
      title="Data & privacy"
      description="Export or delete your data."
    >
      <SettingRow
        label="Export conversations"
        description="Download a copy of your chats. Coming soon."
      >
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => toast.error("Export isn't available yet.")}
        >
          Export
        </Button>
      </SettingRow>
      <SettingRow
        label="Delete conversations"
        description="Archive individual chats from the sidebar. Bulk delete is not available."
      >
        <Button type="button" variant="outline" size="sm" disabled>
          Unavailable
        </Button>
      </SettingRow>
    </SettingsSection>
  );
}

export function UsagePage() {
  const health = useQuery({
    queryKey: ["health", "backend"],
    queryFn: ({ signal }) => getBackendHealth(signal),
  });
  return (
    <SettingsSection level={1}
      title="Usage"
      description="Detailed usage is coming soon."
    >
      <SettingRow label="Service status">
        <p className="text-body">
          {health.isPending
            ? "Loading…"
            : health.error
              ? "Unavailable"
              : health.data?.status}
        </p>
      </SettingRow>
    </SettingsSection>
  );
}

export function ApiKeysPage() {
  const user = useCurrentUser();
  const repo = user.data?.id ? getApiKeyRepository(user.data.id) : null;
  const list = useQuery({
    queryKey: ["api-keys"],
    queryFn: () => repo!.list(),
    enabled: Boolean(repo),
  });
  const [name, setName] = useState("");
  const [secret, setSecret] = useState<string | null>(null);

  return (
    <SettingsSection level={1}
      title="API keys"
      description="Copy a secret when you create it. It is shown only once."
    >
      <div className="flex gap-2 py-4">
        <Input
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Key name"
          aria-label="API key name"
        />
        <Button
          type="button"
          onClick={async () => {
            if (!repo) return;
            const created = await repo.create(name);
            setSecret(created.secret);
            setName("");
            void list.refetch();
          }}
        >
          Create
        </Button>
      </div>
      {secret ? (
        <p className="pb-3 text-body">
          Secret (shown once): <code>{secret}</code>
        </p>
      ) : null}
      {(list.data ?? []).map((key) => (
        <SettingRow key={key.id} label={key.name} description={key.prefix}>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={async () => {
              await repo?.revoke(key.id);
              void list.refetch();
            }}
          >
            Revoke
          </Button>
        </SettingRow>
      ))}
    </SettingsSection>
  );
}

/**
 * Where the user help lives. None yet, so Help shows no Documentation row:
 * set a URL here to bring it back.
 */
const HELP_DOCUMENTATION_URL: string | null = null;

export function HelpPage() {
  return (
    <SettingsSection
      level={1}
      title="Help"
      description={HELP_DOCUMENTATION_URL ? "Documentation and shortcuts." : "Keyboard shortcuts."}
    >
      {HELP_DOCUMENTATION_URL ? (
        <SettingRow label="Documentation">
          <a
            href={HELP_DOCUMENTATION_URL}
            target="_blank"
            rel="noreferrer"
            className="text-body underline underline-offset-4"
          >
            Open the help guide
          </a>
        </SettingRow>
      ) : null}
      <SettingRow
        label="Keyboard shortcuts"
        description="Press ? anywhere in the workspace."
      >
        <kbd className="rounded-md border border-border px-2 py-0.5 text-caption">?</kbd>
      </SettingRow>
    </SettingsSection>
  );
}

export function AdminPage() {
  return (
    <SettingsSection level={1} title="Admin">
      <p className="py-6 text-body text-muted-foreground">
        Admin tools are coming soon.
      </p>
    </SettingsSection>
  );
}
