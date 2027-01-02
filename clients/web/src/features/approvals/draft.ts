import type { ApprovalDraft } from "@/types/api";

/** How a field of a message is shown and edited. */
export interface DraftField {
  name: string;
  label: string;
  /** What is shown, and what an edit starts from. */
  value: string;
  multiline: boolean;
  /** Names someone or somewhere: checked for look-alike letters. */
  address: boolean;
  /** False for a field this version doesn't know: shown, never changed. */
  editable: boolean;
  /** The message holds a list, shown with commas. */
  list: boolean;
}

const KNOWN: ReadonlyArray<
  Pick<DraftField, "name" | "label"> & { address?: true; multiline?: true }
> = [
  { name: "to", label: "To", address: true },
  { name: "cc", label: "Cc", address: true },
  { name: "bcc", label: "Bcc", address: true },
  { name: "subject", label: "Subject" },
  { name: "body", label: "Message", multiline: true },
  { name: "channel", label: "Channel", address: true },
  { name: "text", label: "Message", multiline: true },
];

const isTextList = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");

const isEmpty = (value: unknown) =>
  value == null || (Array.isArray(value) && value.length === 0);

/** Every field of the message: the known ones in reading order, then the rest. */
export function draftFields(draft: ApprovalDraft): DraftField[] {
  const known = KNOWN.flatMap(({ name, label, address, multiline }) => {
    const value = draft.fields[name];
    if (isEmpty(value)) return [];
    const list = isTextList(value);
    const text = typeof value === "string";
    return {
      name,
      label,
      value: list
        ? value.join(", ")
        : text
          ? value
          : JSON.stringify(value, null, 2),
      multiline: Boolean(multiline),
      address: Boolean(address),
      editable: list || text,
      list,
    };
  });
  const names = new Set(KNOWN.map(({ name }) => name));
  const rest = Object.entries(draft.fields)
    .filter(([name]) => !names.has(name))
    .map(([name, value]) => ({
      name,
      label: name,
      value:
        typeof value === "string"
          ? value
          : (JSON.stringify(value, null, 2) ?? ""),
      multiline: true,
      address: false,
      editable: false,
      list: false,
    }));
  return [...known, ...rest];
}

/** The changed fields, as the API takes them. Empty: nothing was changed. */
export function editedPayload(
  fields: readonly DraftField[],
  values: Readonly<Record<string, string>>,
): Record<string, unknown> {
  return Object.fromEntries(
    fields
      .filter(
        ({ name, editable, value }) =>
          editable && values[name] !== undefined && values[name] !== value,
      )
      .map(({ name, list }) => [
        name,
        list
          ? values[name]!
              .split(",")
              .map((item) => item.trim())
              .filter(Boolean)
          : values[name],
      ]),
  );
}

/** The label of a field the API names, for a message about it. */
export function fieldLabel(name: string): string {
  return KNOWN.find((field) => field.name === name)?.label ?? name;
}
