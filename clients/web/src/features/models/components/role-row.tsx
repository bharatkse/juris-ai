"use client";

import { useId, type ReactNode } from "react";

import { Select } from "@/components/ui/select";

export type Option = { value: string; label: string; disabled?: boolean };

/**
 * One role: a provider select and, next to it, a model select (left out
 * when ``models`` is null), with lines of help under them. Side by side on
 * a wide screen, stacked on a narrow one.
 */
export function RoleRow({
  title,
  testId,
  provider,
  providers,
  model,
  models,
  disabled,
  onProvider,
  onModel,
  children,
}: {
  title: string;
  testId: string;
  provider: string;
  providers: readonly Option[];
  model: string;
  models: readonly Option[] | null;
  disabled: boolean;
  onProvider: (value: string) => void;
  onModel: (value: string) => void;
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <div
      className="flex flex-col gap-2 border-b border-border py-4 last:border-b-0 sm:flex-row sm:gap-4"
      data-role-row={testId}
    >
      <p
        id={`${id}-title`}
        className="text-body font-medium text-foreground sm:w-36 sm:shrink-0 sm:pt-2"
      >
        {title}
      </p>
      <div className="min-w-0 flex-1">
        <div className="flex flex-col gap-2 sm:flex-row">
          <Select
            aria-label={`${title}: provider`}
            className="w-full sm:w-44"
            value={provider}
            disabled={disabled}
            aria-describedby={`${id}-help`}
            onChange={(event) => onProvider(event.target.value)}
          >
            {providers.map((option) => (
              <option
                key={option.value}
                value={option.value}
                disabled={option.disabled}
              >
                {option.label}
              </option>
            ))}
          </Select>
          {models ? (
            <Select
              aria-label={`${title}: model`}
              className="w-full min-w-0 sm:w-80"
              value={model}
              disabled={disabled}
              aria-describedby={`${id}-help`}
              onChange={(event) => onModel(event.target.value)}
            >
              {models.map((option) => (
                <option
                  key={option.value}
                  value={option.value}
                  disabled={option.disabled}
                >
                  {option.label}
                </option>
              ))}
            </Select>
          ) : null}
        </div>
        <div
          id={`${id}-help`}
          className="mt-1 space-y-0.5 text-caption text-muted-foreground"
        >
          {children}
        </div>
      </div>
    </div>
  );
}
