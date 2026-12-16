"use client";

import type { ReactNode } from "react";

import { useCapabilities } from "@/features/capabilities/queries";

import { errorMessage } from "../labels";
import { useDefaults, useMySettings, useProviders } from "../queries";
import { GlobalDefaults } from "./global-defaults";
import { ProviderSection } from "./provider-section";
import { RoleSelects } from "./role-selects";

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
 * Settings → Models: which model plans and which answers for the user
 * (their pick, or the global default), then for whoever may manage
 * settings the global defaults and each provider's key and models.
 */
export function ModelsPage() {
  const capabilities = useCapabilities();
  const canManage = capabilities.data?.can_manage_settings ?? false;
  const ownModels = capabilities.data?.llm_user_overrides ?? false;
  const mine = useMySettings(ownModels);
  const providers = useProviders(canManage);
  const defaults = useDefaults(canManage);

  let body: ReactNode;
  if (capabilities.isPending) {
    body = loading;
  } else if (!ownModels && !canManage) {
    body = (
      <p className="text-body text-muted-foreground">
        Your administrator chooses the models for everyone. There is nothing to
        set here.
      </p>
    );
  } else {
    body = (
      <>
        {ownModels ? (
          mine.isError ? (
            <Failed
              error={mine.error}
              fallback="Your model settings could not be loaded."
            />
          ) : mine.data ? (
            <Section
              id="models-mine"
              title="Your models"
              description="Leave a role on the default, or pick a model of your own. Changes apply from your next question."
            >
              <RoleSelects settings={mine.data} />
            </Section>
          ) : (
            loading
          )
        ) : null}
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
          ) : providers.data && defaults.data ? (
            <>
              <Section
                id="models-defaults"
                title="Default models"
                description="What everyone runs with unless they pick their own."
              >
                <GlobalDefaults
                  defaults={defaults.data}
                  providers={providers.data}
                />
              </Section>
              {providers.data.map((provider) => (
                <ProviderSection key={provider.provider} provider={provider} />
              ))}
            </>
          ) : (
            loading
          )
        ) : null}
      </>
    );
  }

  return (
    <div className="space-y-10">
      <div>
        <h1 className="text-h1 font-semibold">Models</h1>
        <p className="mt-2 text-body leading-6 text-muted-foreground">
          Which models plan and answer your questions, and the providers they
          come from.
        </p>
      </div>
      {body}
    </div>
  );
}
