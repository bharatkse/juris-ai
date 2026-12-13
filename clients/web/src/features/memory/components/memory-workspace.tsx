"use client";

import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, Copy, Plus, RefreshCw, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { InfoTip } from "@/components/ui/info-tip";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useCapabilities } from "@/features/capabilities/queries";
import { Textarea } from "@/components/ui/textarea";
import { COPY } from "@/constants/copy";
import { memorySaveError } from "@/features/memory/errors";
import {
  memoryKeys,
  useClearMemories,
  useCreateMemory,
  useDeleteMemory,
  useMemories,
  useMemory,
  useMemoryPersistence,
  useMemorySettings,
  useUpdateMemory,
  useUpdateMemorySettings,
} from "@/features/memory/queries";
import {
  MEMORY_KIND_LABELS,
  MEMORY_KINDS,
  MEMORY_MAX_CONTENT_CHARS,
  memoryText,
  normalizeMemoryText,
  type MemoryRecord,
  type MemorySort,
} from "@/features/memory/types";
import { cn } from "@/lib/utils";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";

export function MemoryWorkspace({ selectedId }: { selectedId?: string }) {
  const router = useRouter();
  const settings = useMemorySettings();
  const capabilities = useCapabilities();
  const memoryAvailable = capabilities.data?.memory ?? true;
  const updateSettings = useUpdateMemorySettings();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<MemorySort>("updated");
  const [kind, setKind] = useState("");
  const memories = useMemories(
    { search, sort, kind: kind || undefined },
    Boolean(settings.data?.enabled),
  );
  const selected = useMemory(selectedId);
  const create = useCreateMemory();
  const update = useUpdateMemory();
  const remove = useDeleteMemory();
  const clearAll = useClearMemories();
  const persistence = useMemoryPersistence();
  const [confirmOff, setConfirmOff] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftContent, setDraftContent] = useState("");
  const [draftKind, setDraftKind] = useState("fact");
  const [editing, setEditing] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const items = useMemo(() => memories.data ?? [], [memories.data]);
  const kinds = useMemo(
    () => Array.from(new Set(items.map((item) => item.kind))).sort(),
    [items],
  );

  const mobileDetail = Boolean(selectedId);
  // The server keeps one short line per memory, so in http mode the editor
  // is a single field; device (local) memory keeps title + body.
  const singleField = persistence === "http";

  function startDraft(record?: MemoryRecord) {
    setSaveError(null);
    setDraftKind(record?.kind ?? "fact");
    if (!record) {
      setDraftTitle("");
      setDraftContent("");
    } else if (singleField) {
      setDraftTitle("");
      setDraftContent(memoryText(record));
    } else {
      setDraftTitle(record.title);
      setDraftContent(record.content);
    }
  }

  function onSaveFailed(error: unknown) {
    const failure = memorySaveError(error);
    if (failure.kind === "disabled") {
      setAdding(false);
      setEditing(false);
      void queryClient.invalidateQueries({ queryKey: memoryKeys.settings() });
      toast.error("Memory is off", {
        description: "Turn memory on to add or edit memories.",
        action: {
          label: "Memory settings",
          onClick: () => router.push("/settings/memory"),
        },
      });
    } else if (failure.kind === "inline") {
      setSaveError(failure.message);
    } else {
      toast.error(failure.message);
    }
  }

  async function setEnabled(enabled: boolean) {
    try {
      await updateSettings.mutateAsync(enabled);
      toast.success(enabled ? "Memory turned on." : "Memory turned off.");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Could not update memory.");
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-1">
          <h1 className="text-h1 font-semibold">Memory</h1>
          {persistence === "local" ? (
            <InfoTip label="Where memories are stored" text={COPY.memoryStorage} />
          ) : null}
        </div>
        <p className="mt-2 text-body leading-6 text-muted-foreground">
          Facts the assistant can reuse across conversations.
        </p>
      </div>

      {settings.error && !settings.data ? (
        <Alert tone="error">
          <AlertTitle>Could not load memory settings</AlertTitle>
          <AlertDescription>
            <Button type="button" variant="outline" size="sm" onClick={() => void settings.refetch()}>
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface px-4 py-3">
        <div>
          <p className="text-body font-medium">Use memory in conversations</p>
          <p className="text-body text-muted-foreground">
            {memoryAvailable
              ? "Turning this off deletes every saved memory on the server."
              : "Memory needs document search, which isn't enabled in this deployment."}
          </p>
        </div>
        {settings.isPending ? (
          <Skeleton className="h-6 w-10" />
        ) : (
          <Switch
            checked={Boolean(settings.data?.enabled)}
            // Memory needs document search; it can't be turned on while the
            // deployment runs without it (it can still be turned off).
            disabled={!memoryAvailable && !settings.data?.enabled}
            label="Use memory in conversations"
            onCheckedChange={(checked) => {
              if (!checked) setConfirmOff(true);
              else void setEnabled(true);
            }}
          />
        )}
      </div>

      {settings.data?.enabled ? (
        <div className="flex min-h-[28rem] overflow-hidden rounded-lg border border-border bg-surface md:min-h-[32rem]">
          <div
            className={cn(
              "w-full border-border md:w-[240px] md:shrink-0 md:border-r",
              mobileDetail && "hidden md:flex md:flex-col",
              !mobileDetail && "flex flex-col",
            )}
          >
            <div className="space-y-2 border-b border-border p-3">
              <Button
                type="button"
                size="sm"
                className="w-full"
                onClick={() => {
                  setAdding(true);
                  startDraft();
                }}
              >
                <Plus
                  className={ICON_SIZES.inline}
                  strokeWidth={ICON_STROKE}
                  aria-hidden="true"
                />
                Add memory
              </Button>
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search"
                aria-label="Search memories"
              />
              <div className="flex gap-2">
                <Select
                  size="sm"
                  className="flex-1"
                  value={sort}
                  onChange={(event) => setSort(event.target.value as MemorySort)}
                  aria-label="Sort memories"
                >
                  <option value="updated">Updated</option>
                  <option value="created">Created</option>
                </Select>
                <Select
                  size="sm"
                  className="flex-1"
                  value={kind}
                  onChange={(event) => setKind(event.target.value)}
                  aria-label="Filter by source"
                >
                  <option value="">All sources</option>
                  {kinds.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </Select>
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {memories.isPending ? (
                <div className="space-y-2 p-3" aria-label="Loading memories">
                  <Skeleton className="h-14" />
                  <Skeleton className="h-14" />
                </div>
              ) : memories.error ? (
                <div className="p-3">
                  <Button type="button" variant="ghost" size="sm" onClick={() => void memories.refetch()}>
                    <RefreshCw
                      className={ICON_SIZES.chip}
                      strokeWidth={ICON_STROKE}
                      aria-hidden="true"
                    />
                    Retry
                  </Button>
                </div>
              ) : items.length === 0 ? (
                <p className="p-4 text-body text-muted-foreground">No saved memories yet.</p>
              ) : (
                <ul>
                  {items.map((item) => (
                    <li key={item.id}>
                      <Link
                        href={`/settings/memory/${item.id}`}
                        className={cn(
                          "block border-b border-border px-3 py-3 hover:bg-hover",
                          selectedId === item.id && "bg-hover",
                        )}
                      >
                        <p className="truncate text-body font-medium">{item.title}</p>
                        {item.content ? (
                          <p className="mt-0.5 truncate text-caption text-muted-foreground">
                            {item.content}
                          </p>
                        ) : null}
                        <p className="mt-1 text-caption text-muted-foreground">
                          {item.kind} · {new Date(item.updated_at).toLocaleDateString()}
                        </p>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="border-t border-border p-3">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="w-full"
                onClick={() => setConfirmClear(true)}
              >
                Clear all memory
              </Button>
            </div>
          </div>

          <div
            className={cn(
              "min-w-0 flex-1",
              !mobileDetail && "hidden md:block",
            )}
          >
            {adding ? (
              <MemoryEditor
                singleField={singleField}
                title={draftTitle}
                content={draftContent}
                kind={draftKind}
                error={saveError}
                onTitle={setDraftTitle}
                onContent={setDraftContent}
                onKind={setDraftKind}
                onCancel={() => setAdding(false)}
                onSave={async () => {
                  try {
                    const record = await create.mutateAsync({
                      title: draftTitle,
                      content: draftContent,
                      kind: draftKind,
                    });
                    setAdding(false);
                    router.push(`/settings/memory/${record.id}`);
                    toast.success("Memory saved.");
                  } catch (error) {
                    onSaveFailed(error);
                  }
                }}
                saving={create.isPending}
              />
            ) : selectedId ? (
              <MemoryDetail
                record={selected.data}
                loading={selected.isPending}
                error={selected.error}
                editing={editing}
                onEdit={() => {
                  if (selected.data) {
                    startDraft(selected.data);
                    setEditing(true);
                  }
                }}
                onCancel={() => setEditing(false)}
                singleField={singleField}
                title={draftTitle}
                content={draftContent}
                kind={draftKind}
                saveError={saveError}
                onTitle={setDraftTitle}
                onContent={setDraftContent}
                onKind={setDraftKind}
                onSave={async () => {
                  try {
                    await update.mutateAsync({
                      id: selectedId,
                      draft: {
                        title: draftTitle,
                        content: draftContent,
                        kind: draftKind,
                      },
                    });
                    setEditing(false);
                    toast.success("Memory updated.");
                  } catch (error) {
                    onSaveFailed(error);
                  }
                }}
                saving={update.isPending}
                onDelete={() => setDeleteId(selectedId)}
                onBack={() => router.push("/settings/memory")}
              />
            ) : (
              <div className="flex h-full items-center justify-center p-8 text-body text-muted-foreground">
                Select a memory or add one.
              </div>
            )}
          </div>
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmOff}
        onOpenChange={setConfirmOff}
        title="Turn memory off?"
        description={COPY.memoryOffWarning}
        confirmLabel="Turn off and delete"
        loading={updateSettings.isPending}
        onConfirm={() => void setEnabled(false)}
      />
      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title="Clear all memory?"
        description="Every saved fact will be removed."
        confirmLabel="Clear all"
        loading={clearAll.isPending}
        onConfirm={async () => {
          await clearAll.mutateAsync();
          setConfirmClear(false);
          router.push("/settings/memory");
          toast.success("Memory cleared.");
        }}
      />
      <ConfirmDialog
        open={Boolean(deleteId)}
        onOpenChange={(open) => {
          if (!open) setDeleteId(null);
        }}
        title="Delete this memory?"
        description="This fact will be removed permanently."
        confirmLabel="Delete"
        loading={remove.isPending}
        onConfirm={async () => {
          if (!deleteId) return;
          await remove.mutateAsync(deleteId);
          setDeleteId(null);
          router.push("/settings/memory");
          toast.success("Memory deleted.");
        }}
      />
    </div>
  );
}

interface MemoryEditorProps {
  singleField: boolean;
  title: string;
  content: string;
  kind: string;
  error: string | null;
  onTitle: (value: string) => void;
  onContent: (value: string) => void;
  onKind: (value: string) => void;
  onCancel: () => void;
  onSave: () => Promise<void>;
  saving: boolean;
}

function MemoryEditor({
  singleField,
  title,
  content,
  kind,
  error,
  onTitle,
  onContent,
  onKind,
  onCancel,
  onSave,
  saving,
}: MemoryEditorProps) {
  const length = normalizeMemoryText(content).length;
  const tooLong = singleField && length > MEMORY_MAX_CONTENT_CHARS;
  const empty = singleField ? length === 0 : !title.trim() && !content.trim();
  return (
    <form
      className="space-y-4 p-5"
      onSubmit={(event) => {
        event.preventDefault();
        void onSave();
      }}
    >
      {singleField ? null : (
        <Input
          value={title}
          onChange={(event) => onTitle(event.target.value)}
          placeholder="Title"
          aria-label="Memory title"
        />
      )}
      <div className="space-y-1">
        <Textarea
          value={content}
          onChange={(event) => onContent(event.target.value)}
          placeholder={
            singleField
              ? "One short fact, e.g. Prefers answers that cite the article number."
              : "What should Juris AI remember?"
          }
          rows={singleField ? 4 : 8}
          aria-label={singleField ? "Memory text" : "Memory content"}
          aria-invalid={tooLong || Boolean(error) || undefined}
          aria-describedby={singleField ? "memory-length" : undefined}
        />
        {singleField ? (
          <p
            id="memory-length"
            className={cn(
              "text-right text-caption text-muted-foreground",
              tooLong && "text-danger",
            )}
          >
            {length} / {MEMORY_MAX_CONTENT_CHARS}
          </p>
        ) : null}
      </div>
      <Select
        className="w-full"
        value={kind}
        onChange={(event) => onKind(event.target.value)}
        aria-label="Memory kind"
      >
        {MEMORY_KINDS.map((value) => (
          <option key={value} value={value}>
            {MEMORY_KIND_LABELS[value]}
          </option>
        ))}
        {MEMORY_KINDS.some((value) => value === kind) ? null : (
          <option value={kind}>{kind}</option>
        )}
      </Select>
      {error ? (
        <Alert tone="error">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" loading={saving} disabled={empty || tooLong}>
          Save
        </Button>
      </div>
    </form>
  );
}

function MemoryDetail({
  record,
  loading,
  error,
  editing,
  onEdit,
  onDelete,
  onBack,
  ...editor
}: Omit<MemoryEditorProps, "error"> & {
  record?: MemoryRecord;
  loading: boolean;
  error: unknown;
  editing: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onBack: () => void;
  saveError: string | null;
}) {
  if (loading) {
    return (
      <div className="space-y-3 p-5">
        <Skeleton className="h-6 w-1/2" />
        <Skeleton className="h-32" />
      </div>
    );
  }
  if (error || !record) {
    return (
      <div className="p-5">
        <p className="text-body">Could not load this memory.</p>
        <Button type="button" variant="ghost" size="sm" className="mt-2" onClick={onBack}>
          Back
        </Button>
      </div>
    );
  }

  if (editing) {
    const { saveError, ...editorProps } = editor;
    return <MemoryEditor {...editorProps} error={saveError} />;
  }

  return (
    <div className="flex h-full flex-col p-5">
      <div className="mb-4 flex items-center gap-2 md:hidden">
        <Button type="button" variant="ghost" size="sm" onClick={onBack}>
          <ArrowLeft
            className={ICON_SIZES.inline}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          Back
        </Button>
      </div>
      <h2 className="text-h2 font-semibold">{record.title}</h2>
      <p className="mt-1 text-caption text-muted-foreground">
        {record.kind} · updated {new Date(record.updated_at).toLocaleString()}
      </p>
      {record.content ? (
        <p className="mt-4 whitespace-pre-wrap text-body leading-6">{record.content}</p>
      ) : null}
      {record.source_conversation_id ? (
        <Link
          href={`/app/c/${record.source_conversation_id}`}
          className="mt-4 text-body text-primary underline underline-offset-4"
        >
          Open source conversation
        </Link>
      ) : null}
      <div className="mt-auto flex flex-wrap gap-2 pt-6">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            void navigator.clipboard.writeText(memoryText(record));
            toast.success("Copied.");
          }}
        >
          <Copy
            className={ICON_SIZES.chip}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          Copy
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onEdit}>
          Edit
        </Button>
        <Button type="button" variant="destructive" size="sm" onClick={onDelete}>
          <Trash2
            className={ICON_SIZES.chip}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          Delete
        </Button>
      </div>
    </div>
  );
}
