"use client";

import type { ReactNode } from "react";

import { useCapabilities } from "@/features/capabilities/queries";

import { DefaultModels } from "./default-models";
import { GlobalKeys } from "./global-keys";
import { MyKeys } from "./my-keys";
import { MyModels } from "./my-models";
import { UserAccess } from "./user-access";
import { UserKeysTable } from "./user-keys-table";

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

/**
 * Settings → Models. A user's own models and keys, each shown only while an
 * admin allows it (GET /capabilities); for admins, the defaults every user
 * gets, the shared keys, what users may choose, and users' keys.
 */
export function ModelsPage() {
  const capabilities = useCapabilities();
  const data = capabilities.data;
  const admin = data?.can_manage_settings ?? false;
  const ownModels = data?.llm_user_overrides ?? false;
  const ownKeys = data?.llm_user_api_keys ?? false;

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

      {ownModels ? (
        <Section
          id="models-mine"
          title="Your models"
          description="Choose your own model for planning and for answers, or use the default."
        >
          <MyModels />
        </Section>
      ) : null}
      {ownKeys ? (
        <Section
          id="models-my-keys"
          title="Your API keys"
          description="Add your own provider key. Only its last 4 characters are ever shown, to you or to an administrator."
        >
          <MyKeys />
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
          >
            <GlobalKeys />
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
