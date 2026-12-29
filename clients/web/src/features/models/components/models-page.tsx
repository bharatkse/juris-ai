"use client";

import type { ReactNode } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { PAGES } from "@/config/pages";
import { useCapabilities } from "@/features/capabilities/queries";
import {
  SettingsTabs,
  type SettingsTabSpec,
} from "@/features/settings/components/settings-tabs";

import { errorMessage } from "../labels";
import { useDefaults, useMySettings, useProviders } from "../queries";
import { GlobalDefaults } from "./global-defaults";
import { KeyRow } from "./key-row";
import { DefaultsOnly, RoleSelects } from "./role-selects";

function Section({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="space-y-3">
      <div>
        <h2 id={id} className="text-h2 font-semibold">
          {title}
        </h2>
        <p className="mt-1 text-body text-muted-foreground">{description}</p>
      </div>
      <div className="rounded-lg border border-border bg-surface px-4">
        {children}
      </div>
    </section>
  );
}

function Failed({ error, fallback }: { error: unknown; fallback: string }) {
  return (
    <p role="alert" className="text-body text-danger">
      {errorMessage(error, fallback)}
    </p>
  );
}

const loading = <p className="text-body text-muted-foreground">Loading…</p>;

function MyModels() {
  const mine = useMySettings();
  if (mine.isError) {
    return (
      <Failed
        error={mine.error}
        fallback="Your model settings could not be loaded."
      />
    );
  }
  if (!mine.data) return loading;
  return (
    <Section
      id="models-mine"
      title="My models"
      description={
        mine.data.overrides_enabled
          ? "Follow the default, or pick a provider and one of its models. Changes apply from your next question."
          : "What your questions run with."
      }
    >
      {mine.data.overrides_enabled ? (
        <RoleSelects settings={mine.data} />
      ) : (
        <DefaultsOnly settings={mine.data} />
      )}
    </Section>
  );
}

function DefaultModels() {
  const providers = useProviders(true);
  const defaults = useDefaults(true);
  if (providers.isError) {
    return (
      <Failed
        error={providers.error}
        fallback="The providers could not be loaded."
      />
    );
  }
  if (defaults.isError) {
    return (
      <Failed
        error={defaults.error}
        fallback="The default models could not be loaded."
      />
    );
  }
  if (!providers.data || !defaults.data) return loading;
  return (
    <Section
      id="models-defaults"
      title="Default for everyone"
      description="What everyone runs with unless they pick their own."
    >
      <GlobalDefaults defaults={defaults.data} providers={providers.data} />
    </Section>
  );
}

function ProviderKeys() {
  const providers = useProviders(true);
  if (providers.isError) {
    return (
      <Failed
        error={providers.error}
        fallback="The providers could not be loaded."
      />
    );
  }
  if (!providers.data) return loading;
  return (
    <Section
      id="models-keys"
      title="API keys"
      description="One shared key per provider. New models are checked before anyone can pick them."
    >
      {providers.data
        .filter((provider) => provider.needs_key)
        .map((provider) => (
          <KeyRow key={provider.provider} provider={provider} />
        ))}
    </Section>
  );
}

/**
 * Settings → Models, as tabs: My models (each role: a provider, then one of
 * its models, or the default), then, for whoever may manage settings,
 * Defaults (the models everyone runs with) and API keys (each hosted
 * provider's key). Without manage_settings those tabs aren't listed and
 * their data isn't fetched.
 */
export function ModelsPage() {
  const capabilities = useCapabilities();
  const canManage = capabilities.data?.can_manage_settings ?? false;
  const tabs: SettingsTabSpec[] = [
    { id: "mine", label: "My models", content: () => <MyModels /> },
  ];
  if (canManage) {
    tabs.push(
      { id: "defaults", label: "Defaults", content: () => <DefaultModels /> },
      { id: "keys", label: "API keys", content: () => <ProviderKeys /> },
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={PAGES.models.title}
        description="Which models plan and answer your questions."
      />
      <SettingsTabs tabs={tabs} label="Model sections" idBase="models" />
    </div>
  );
}
