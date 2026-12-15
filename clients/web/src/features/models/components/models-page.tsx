"use client";

import type { ReactNode } from "react";

import { Alert } from "@/components/ui/alert";
import { useCapabilities } from "@/features/capabilities/queries";

import { DefaultModels } from "./default-models";
import { GlobalKeys } from "./global-keys";
import { MyKeys } from "./my-keys";
import { MyModels } from "./my-models";
import { UserAccess } from "./user-access";
import { UserKeysTable } from "./user-keys-table";

/** Shown in place of key entry while keys can't be saved here. */
export const KEY_STORAGE_OFF =
  "Key storage isn't configured: set LLM_CREDENTIALS_MASTER_KEY";
export const OWN_MODELS_OFF = "Custom models are turned off";
export const OWN_KEYS_OFF = "Own API keys are turned off";

/**
 * One section. With `unavailable`, the reason shows above it; with `off`,
 * the reason shows in place of its content (nothing there can work).
 */
function Section({
  id,
  title,
  description,
  unavailable,
  off,
  children,
}: {
  id: string;
  title: string;
  description: string;
  unavailable?: string | null;
  off?: string | null;
  children: ReactNode;
}) {
  const reason = off ?? unavailable;
  return (
    <section aria-labelledby={id} className="space-y-3">
      <div>
        <h2 id={id} className="text-h2 font-semibold">
          {title}
        </h2>
        <p className="mt-1 text-body text-muted-foreground">{description}</p>
      </div>
      {reason ? <Alert tone="warning">{reason}.</Alert> : null}
      {off ? null : (
        <div className="rounded-lg border border-border bg-surface px-4">
          {children}
        </div>
      )}
    </section>
  );
}

/**
 * Settings → Models. For whoever may manage settings (`can_manage_settings`,
 * the one field admin sections go by), every section: something that can't
 * work shows disabled with its reason, never hidden. Other users see their
 * own models and keys only while allowed.
 */
export function ModelsPage() {
  const capabilities = useCapabilities();
  const data = capabilities.data;
  const admin = data?.can_manage_settings ?? false;
  const ownModels = data?.llm_user_overrides ?? false;
  const ownKeys = data?.llm_user_api_keys ?? false;
  const canStore = data?.llm_key_storage_configured ?? false;
  const storageReason = canStore ? null : KEY_STORAGE_OFF;

  return (
    <div className="space-y-10">
      <div>
        <h1 className="text-h1 font-semibold">Models</h1>
        <p className="mt-2 text-body leading-6 text-muted-foreground">
          Which models plan and answer your questions, and the API keys they
          use.
        </p>
      </div>

      {capabilities.isPending ? (
        <p className="text-body text-muted-foreground">Loading…</p>
      ) : !admin && !ownModels && !ownKeys ? (
        <p className="text-body text-muted-foreground">
          Your administrator chooses the models for everyone. There is nothing
          to set here.
        </p>
      ) : null}

      {ownModels || admin ? (
        <Section
          id="models-mine"
          title="Your models"
          description="Choose your own model for planning and for answers, or use the default."
          off={ownModels ? null : OWN_MODELS_OFF}
        >
          <MyModels />
        </Section>
      ) : null}
      {ownKeys || admin ? (
        <Section
          id="models-my-keys"
          title="Your API keys"
          description="Add your own provider key. Only its last 4 characters are ever shown, to you or to an administrator."
          off={ownKeys ? null : OWN_KEYS_OFF}
          unavailable={storageReason}
        >
          <MyKeys canStore={canStore} />
        </Section>
      ) : null}

      {admin ? (
        <>
          <Section
            id="models-defaults"
            title="Default models"
            description="What every question runs with, unless the user chose their own. Changes apply from the next question."
          >
            <DefaultModels />
          </Section>
          <Section
            id="models-shared-keys"
            title="Shared API keys"
            description="Used by everyone without a key of their own. Keys are never shown again: only their last 4 characters."
            unavailable={storageReason}
          >
            <GlobalKeys canStore={canStore} />
          </Section>
          <Section
            id="models-user-access"
            title="What users can choose"
            description="Whether users may choose their own models and add their own keys, and which models they may pick."
          >
            <UserAccess />
          </Section>
          <Section
            id="models-user-keys"
            title="Users' API keys"
            description="Keys users have added: whose, which provider, the last 4 characters. A key can be revoked, never read."
          >
            <UserKeysTable />
          </Section>
        </>
      ) : null}
    </div>
  );
}
