"use client";

import type { ReactNode } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { PAGES } from "@/config/pages";
import { useCapabilities } from "@/features/capabilities/queries";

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

/**
 * Settings → Models, one column: the user's own models (a provider, then
 * one of its models, or the default), then, for whoever may manage
 * settings, the default for everyone and each hosted provider's key.
 * Without manage_settings those two sections aren't rendered at all.
 */
export function ModelsPage() {
  const capabilities = useCapabilities();
  const canManage = capabilities.data?.can_manage_settings ?? false;
  const mine = useMySettings();
  const providers = useProviders(canManage);
  const defaults = useDefaults(canManage);
  const hosted = providers.data?.filter((provider) => provider.needs_key);

  return (
    <div className="space-y-10">
      <PageHeader
        title={PAGES.models.title}
        description="Which models plan and answer your questions."
      />
      {mine.isError ? (
        <Failed
          error={mine.error}
          fallback="Your model settings could not be loaded."
        />
      ) : mine.data ? (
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
      ) : (
        loading
      )}
      {canManage ? (
        providers.isError ? (
          <Failed
            error={providers.error}
            fallback="The providers could not be loaded."
          />
        ) : defaults.isError ? (
          <Failed
            error={defaults.error}
            fallback="The default models could not be loaded."
          />
        ) : providers.data && defaults.data && hosted ? (
          <>
            <Section
              id="models-defaults"
              title="Default for everyone"
              description="What everyone runs with unless they pick their own."
            >
              <GlobalDefaults
                defaults={defaults.data}
                providers={providers.data}
              />
            </Section>
            <Section
              id="models-keys"
              title="API keys"
              description="One shared key per provider. New models are checked before anyone can pick them."
            >
              {hosted.map((provider) => (
                <KeyRow key={provider.provider} provider={provider} />
              ))}
            </Section>
          </>
        ) : (
          loading
        )
      ) : null}
    </div>
  );
}
