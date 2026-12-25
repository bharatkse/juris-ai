"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/layout/page-header";
import { PAGES } from "@/config/pages";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Select } from "@/components/ui/select";
import { useCapabilities } from "@/features/capabilities/queries";
import { SettingsTabs } from "@/features/settings/components/settings-tabs";
import { useUnsavedChange } from "@/features/settings/unsaved-changes";
import { ApiError } from "@/lib/api/errors";

import type { SystemSetting, SystemSettingValue } from "../api";
import {
  useResetSystemSetting,
  useSystemSettings,
  useTestLocalLLM,
  useUpdateSystemSetting,
} from "../queries";
import {
  SECTIONS,
  SYSTEM_TABS,
  labelFor,
  needsConfirmation,
} from "../sections";

const SOURCE_LABEL: Record<SystemSetting["source"], string> = {
  db: "Database",
  env: "Environment",
  default: "Default",
};

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.httpStatus === 409 &&
      error.code === "SETTINGS_VERSION_CONFLICT"
      ? "Someone changed this setting since you loaded it. Reload to see the current value."
      : error.message;
  }
  return "The setting could not be saved.";
}

function SettingField({
  setting,
  ragStatus,
}: {
  setting: SystemSetting;
  ragStatus?: string;
}) {
  const update = useUpdateSystemSetting();
  const reset = useResetSystemSetting();
  const [draft, setDraft] = useState<string>(String(setting.value ?? ""));
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<SystemSettingValue | undefined>(
    undefined,
  );
  const id = `setting-${setting.key.replaceAll(".", "-")}`;
  const disabled = setting.locked || update.isPending || reset.isPending;

  useEffect(() => {
    setDraft(String(setting.value ?? ""));
  }, [setting.value]);
  // A typed value not yet saved (text and number fields save on Save).
  useUnsavedChange(
    setting.value_type !== "bool" &&
      setting.value_type !== "enum" &&
      draft !== String(setting.value ?? ""),
  );

  function save(value: SystemSettingValue) {
    setError(null);
    update.mutate(
      { key: setting.key, value, version: setting.version },
      {
        onSuccess: (saved) =>
          toast.success(
            saved.requires_restart
              ? `${labelFor(setting.key)} saved. It applies after a restart.`
              : `${labelFor(setting.key)} saved.`,
          ),
        onError: (failure) => setError(errorMessage(failure)),
      },
    );
  }

  function request(value: SystemSettingValue) {
    if (needsConfirmation(setting.key, value)) {
      setPending(value);
      return;
    }
    save(value);
  }

  function parsed(): SystemSettingValue {
    if (setting.value_type === "int" || setting.value_type === "float") {
      return draft.trim() === "" ? null : Number(draft);
    }
    if (setting.key === "llm.local.base_url" && draft.trim() === "")
      return null;
    return draft;
  }

  let control: React.ReactNode;
  if (setting.value_type === "bool") {
    control = (
      <Switch
        id={id}
        checked={Boolean(setting.value)}
        disabled={disabled}
        label={labelFor(setting.key)}
        onCheckedChange={(checked) => request(checked)}
      />
    );
  } else if (setting.value_type === "enum") {
    control = (
      <Select
        id={id}
        aria-label={labelFor(setting.key)}
        className="w-full"
        value={String(setting.value)}
        disabled={disabled}
        onChange={(event) => request(event.target.value)}
      >
        {setting.choices.map((choice) => (
          <option key={choice} value={choice}>
            {choice}
          </option>
        ))}
      </Select>
    );
  } else {
    const numeric =
      setting.value_type === "int" || setting.value_type === "float";
    control = (
      <form
        className="flex w-full gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          request(parsed());
        }}
      >
        <Input
          id={id}
          aria-label={labelFor(setting.key)}
          aria-invalid={error ? true : undefined}
          type={numeric ? "number" : "text"}
          step={setting.value_type === "float" ? "any" : undefined}
          min={setting.minimum ?? undefined}
          max={setting.maximum ?? undefined}
          value={draft}
          disabled={disabled}
          onChange={(event) => setDraft(event.target.value)}
        />
        <Button
          type="submit"
          size="sm"
          variant="outline"
          disabled={disabled || draft === String(setting.value ?? "")}
          loading={update.isPending}
        >
          Save
        </Button>
      </form>
    );
  }

  return (
    <div
      className="flex flex-col gap-3 border-b border-border py-4 last:border-b-0"
      data-setting={setting.key}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-8">
        <div className="min-w-0 flex-1">
          <label htmlFor={id} className="text-body font-medium text-foreground">
            {labelFor(setting.key)}
          </label>
          <p className="mt-1 text-body leading-6 text-muted-foreground">
            {setting.description}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <Badge>{SOURCE_LABEL[setting.source]}</Badge>
            {setting.locked ? <Badge tone="warning">Locked</Badge> : null}
            {setting.requires_restart ? (
              <Badge tone="warning">Restart required</Badge>
            ) : null}
            {setting.key === "rag.enabled" && ragStatus ? (
              <Badge>{`Status: ${ragStatus}`}</Badge>
            ) : null}
          </div>
        </div>
        <div className="flex w-full shrink-0 flex-col items-stretch gap-2 sm:w-72 sm:items-end">
          {control}
          {setting.source === "db" && !setting.locked ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={disabled}
              loading={reset.isPending}
              onClick={() => {
                setError(null);
                reset.mutate(
                  { key: setting.key, version: setting.version },
                  {
                    onSuccess: () =>
                      toast.success(
                        `${labelFor(setting.key)} reset to its default.`,
                      ),
                    onError: (failure) => setError(errorMessage(failure)),
                  },
                );
              }}
            >
              Reset to default
            </Button>
          ) : null}
        </div>
      </div>
      {error ? (
        <p role="alert" className="text-body text-danger">
          {error}
        </p>
      ) : null}
      <ConfirmDialog
        open={pending !== undefined}
        onOpenChange={(open) => {
          if (!open) setPending(undefined);
        }}
        title={
          setting.key === "rag.enabled"
            ? "Turn off document search?"
            : "Change the routing provider?"
        }
        description={
          setting.key === "rag.enabled"
            ? "New answers will be general information without citations, and saved memory stops being used. Turns already running finish as they started."
            : "Planning moves to a different model on the next request. If the local model is unreachable, requests fail until it is back or routing is switched again."
        }
        confirmLabel="Change"
        onConfirm={() => {
          const value = pending;
          setPending(undefined);
          if (value !== undefined) save(value);
        }}
      />
    </div>
  );
}

function TestConnection() {
  const test = useTestLocalLLM();
  const result = test.data;
  return (
    <div className="flex flex-col gap-2 py-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="text-body font-medium text-foreground">
            Test connection
          </p>
          <p className="mt-1 text-body text-muted-foreground">
            Checks the saved Ollama URL and model. Nothing is changed.
          </p>
        </div>
        <Button
          size="sm"
          variant="outline"
          loading={test.isPending}
          onClick={() => test.mutate({})}
        >
          Test connection
        </Button>
      </div>
      {result ? (
        <p
          role="status"
          className={
            result.error
              ? "text-body text-danger"
              : "text-body text-muted-foreground"
          }
        >
          {result.error
            ? result.error
            : `Reachable in ${result.latency_ms} ms; the model is available.`}
        </p>
      ) : null}
      {test.error ? (
        <p role="alert" className="text-body text-danger">
          {errorMessage(test.error)}
        </p>
      ) : null}
    </div>
  );
}

export function SystemSettingsPage() {
  const capabilities = useCapabilities();
  const canManage = capabilities.data?.can_manage_settings ?? false;
  const settings = useSystemSettings(canManage);

  if (capabilities.isLoading) {
    return <p className="text-body text-muted-foreground">Loading…</p>;
  }
  if (!canManage) {
    return (
      <PageHeader
        title={PAGES.system.title}
        description="Only administrators can manage system settings."
      />
    );
  }

  const byKey = new Map(
    (settings.data ?? []).map((setting) => [setting.key, setting]),
  );

  const sectionsFor = (ids: readonly string[]) =>
    SECTIONS.filter((section) => ids.includes(section.id)).map((section) => (
      <section
        key={section.title}
        aria-labelledby={`section-${section.id}`}
        className="space-y-3"
      >
        <div>
          <h2 id={`section-${section.id}`} className="text-h2 font-semibold">
            {section.title}
          </h2>
          <p className="mt-1 text-body text-muted-foreground">
            {section.description}
          </p>
        </div>
        <div className="rounded-lg border border-border bg-surface px-4">
          {section.keys.map((key) => {
            const setting = byKey.get(key);
            return setting ? (
              <SettingField
                key={key}
                setting={setting}
                ragStatus={capabilities.data?.rag}
              />
            ) : null;
          })}
          {section.id === "local-llm" ? <TestConnection /> : null}
        </div>
      </section>
    ));

  return (
    <div className="space-y-6">
      <PageHeader
        title={PAGES.system.title}
        description="Runtime settings for every user. Most apply to the next request without a restart."
      />
      {settings.isError ? (
        <p role="alert" className="text-body text-danger">
          {errorMessage(settings.error)}
        </p>
      ) : null}
      <SettingsTabs
        label="System sections"
        idBase="system"
        tabs={SYSTEM_TABS.map((tab) => ({
          id: tab.id,
          label: tab.label,
          content: () => (
            <div className="space-y-8">{sectionsFor(tab.sections)}</div>
          ),
        }))}
      />
    </div>
  );
}
