"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { NavIcon } from "@/components/layout/nav-item";
import { RowMenu } from "@/components/layout/row-menu";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormDialog } from "@/components/ui/form-dialog";
import { DeviceHint } from "@/components/ui/device-hint";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ICONS, ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { useCurrentUser } from "@/features/auth/use-current-user";
import { DocumentThumbnail } from "@/features/documents/components/document-thumbnail";
import {
  fileTypeLabel,
  filterDocuments,
  formatBytes,
  formatUploadDate,
  sortDocuments,
  type LibraryLayout,
  type LibrarySort,
} from "@/features/documents/format";
import {
  useAddDocument,
  useDocumentPersistence,
  useDocuments,
  useRemoveDocument,
  useRenameDocument,
} from "@/features/documents/queries";
import type {
  IngestionStatus,
  LibraryDocument,
} from "@/features/documents/types";
import {
  useAttachProjectDocument,
  useProjects,
} from "@/features/projects/queries";
import {
  readVersioned,
  userStoreKey,
  writeVersioned,
  browserStorage,
} from "@/lib/local-store";
import { cn } from "@/lib/utils";

const LAYOUT_FEATURE = "library-layout";

function readLayout(userId?: string): LibraryLayout {
  const storage = browserStorage();
  if (!storage || !userId) return "grid";
  const value = readVersioned<LibraryLayout>(
    storage,
    userStoreKey(userId, LAYOUT_FEATURE),
    "grid",
  );
  return value === "list" ? "list" : "grid";
}

function statusLabel(status: IngestionStatus): string {
  if (status === "processing") return "Processing";
  if (status === "failed") return "Failed";
  return "Ready";
}

export function LibraryPage() {
  const router = useRouter();
  const user = useCurrentUser();
  const documents = useDocuments();
  const add = useAddDocument();
  const rename = useRenameDocument();
  const remove = useRemoveDocument();
  const projects = useProjects();
  const attach = useAttachProjectDocument();
  const persistence = useDocumentPersistence();
  const [layout, setLayout] = useState<LibraryLayout>("grid");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<LibrarySort>("recent");
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [renameTarget, setRenameTarget] = useState<LibraryDocument | null>(
    null,
  );
  const [renameValue, setRenameValue] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<LibraryDocument | null>(
    null,
  );
  const [projectTarget, setProjectTarget] = useState<LibraryDocument | null>(
    null,
  );
  const [projectId, setProjectId] = useState("");

  useEffect(() => {
    setLayout(readLayout(user.data?.id));
  }, [user.data?.id]);

  function persistLayout(next: LibraryLayout) {
    setLayout(next);
    const storage = browserStorage();
    if (!storage || !user.data?.id) return;
    writeVersioned(storage, userStoreKey(user.data.id, LAYOUT_FEATURE), next);
  }

  const items = sortDocuments(
    filterDocuments(documents.data ?? [], search),
    sort,
  );

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-6xl px-4 py-8 sm:px-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-h1 font-semibold">
              Library
            </h1>
            <p className="mt-2 text-body text-muted-foreground">
              Documents for this workspace. Chat uploads still travel with POST
              /chat.
            </p>
            <DeviceHint persistence={persistence} />
          </div>
          <label className="inline-flex cursor-pointer items-center rounded-md bg-primary px-3 py-2 text-body font-semibold text-primary-foreground">
            {add.isPending ? "Uploading…" : "Upload"}
            <input
              type="file"
              className="sr-only"
              aria-label="Upload"
              disabled={add.isPending}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = "";
                if (!file) return;
                void add
                  .mutateAsync({
                    name: file.name,
                    mime: file.type || "application/octet-stream",
                    size: file.size,
                    file,
                  })
                  .catch((error: unknown) =>
                    toast.error(
                      error instanceof Error
                        ? error.message
                        : "Could not upload.",
                    ),
                  );
              }}
            />
          </label>
        </div>

        {add.isPending ? (
          <div
            className="mt-4 h-1 overflow-hidden rounded-full bg-hover"
            role="progressbar"
            aria-label="Upload progress"
            aria-valuetext="Uploading"
          >
            <div className="h-full w-1/3 animate-pulse bg-primary motion-reduce:animate-none" />
          </div>
        ) : null}

        <div className="mt-6 flex flex-wrap items-center gap-2">
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search documents"
            aria-label="Search documents"
            className="max-w-xs"
          />
          <label className="flex items-center gap-2 text-body text-muted-foreground">
            Sort
            <select
              className="h-10 rounded-md border border-border bg-surface px-3 text-body text-foreground"
              value={sort}
              aria-label="Sort documents"
              onChange={(event) => setSort(event.target.value as LibrarySort)}
            >
              <option value="recent">Recent</option>
              <option value="name">Name</option>
            </select>
          </label>
          <div
            className="ml-auto inline-flex h-10 items-center gap-0.5 rounded-md border border-border bg-surface p-[3px]"
            role="group"
            aria-label="Library layout"
          >
            {(
              [
                { value: "grid", label: "Grid", icon: ICONS.grid },
                { value: "list", label: "List", icon: ICONS.list },
              ] as const
            ).map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={option.label}
                aria-pressed={layout === option.value}
                onClick={() => persistLayout(option.value)}
                className={cn(
                  "inline-flex size-8 items-center justify-center rounded-sm text-muted-foreground outline-none transition-colors duration-fast hover:bg-hover hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring",
                  layout === option.value && "bg-muted text-foreground",
                )}
              >
                <NavIcon icon={option.icon} size="menu" />
              </button>
            ))}
          </div>
        </div>

        {documents.isPending ? (
          <div
            className="mt-6 grid gap-4"
            style={{
              gridTemplateColumns:
                "repeat(auto-fill, minmax(min(100%, 200px), 1fr))",
            }}
            aria-label="Loading library"
          >
            {Array.from({ length: 6 }, (_, index) => (
              <Skeleton key={index} className="aspect-[4/3]" />
            ))}
          </div>
        ) : documents.isError ? (
          <div className="mt-8">
            <p className="text-body text-muted-foreground">
              Could not load your library.
            </p>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="mt-2"
              onClick={() => void documents.refetch()}
            >
              <RefreshCw
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              Retry
            </Button>
          </div>
        ) : (documents.data ?? []).length === 0 ? (
          <div className="mt-16 flex flex-col items-center text-center">
            <span className="text-muted-foreground">
              <NavIcon icon={ICONS.library} size="empty" />
            </span>
            <p className="mt-3 text-body font-medium">No documents yet</p>
            <p className="mt-1 text-body text-muted-foreground">
              Upload a file to keep it in your library.
            </p>
            <label className="mt-4 inline-flex cursor-pointer items-center rounded-md bg-primary px-3 py-2 text-body font-semibold text-primary-foreground">
              Upload
              <input
                type="file"
                className="sr-only"
                aria-label="Upload a document"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (!file) return;
                  void add.mutateAsync({
                    name: file.name,
                    mime: file.type || "application/octet-stream",
                    size: file.size,
                    file,
                  });
                }}
              />
            </label>
          </div>
        ) : items.length === 0 ? (
          <p className="mt-8 text-body text-muted-foreground">
            No documents match that search.
          </p>
        ) : (
          <ul
            className={cn(
              "mt-6",
              layout === "grid" && "grid gap-4",
              layout === "list" && "flex flex-col gap-3",
            )}
            style={
              layout === "grid"
                ? {
                    gridTemplateColumns:
                      "repeat(auto-fill, minmax(min(100%, 200px), 1fr))",
                  }
                : undefined
            }
          >
            {items.map((document) => {
              const status = document.status ?? "ready";
              return (
                <li key={document.id} className="min-w-0">
                  <article
                    className={cn(
                      "group relative rounded-lg border border-border bg-surface",
                      layout === "list" && "flex items-center gap-3 p-2",
                      layout === "grid" && "flex h-full flex-col",
                    )}
                  >
                    <Link
                      href={`/library/${document.id}`}
                      aria-label={document.name}
                      className={cn(
                        "min-w-0 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        layout === "grid" && "flex flex-1 flex-col p-3",
                        layout === "list" &&
                          "flex min-w-0 flex-1 items-center gap-3",
                      )}
                    >
                      <div className={cn(layout === "list" && "w-24 shrink-0")}>
                        <DocumentThumbnail document={document} />
                      </div>
                      <div
                        className={cn("min-w-0", layout === "grid" && "mt-3")}
                      >
                        <p className="line-clamp-2 text-body font-medium">
                          {document.name}
                        </p>
                        <p className="mt-1 flex flex-wrap items-center gap-2 text-caption text-muted-foreground">
                          <span className="rounded-md border border-border px-1.5 py-0.5">
                            {fileTypeLabel(document.mime, document.name)}
                          </span>
                          <span>{formatBytes(document.size)}</span>
                          <span>{formatUploadDate(document.created_at)}</span>
                          <span
                            className={cn(
                              "rounded-md px-1.5 py-0.5",
                              status === "failed" && "bg-danger/10 text-danger",
                              status === "processing" &&
                                "bg-hover text-foreground",
                              status === "ready" &&
                                "bg-success/10 text-success",
                            )}
                          >
                            {statusLabel(status)}
                          </span>
                        </p>
                      </div>
                    </Link>
                    <div
                      className={cn(
                        "absolute right-2 top-2",
                        layout === "list" && "static",
                      )}
                    >
                      <RowMenu
                        label={document.name}
                        open={menuFor === document.id}
                        onOpenChange={(next) =>
                          setMenuFor(next ? document.id : null)
                        }
                        actions={[
                          {
                            icon: ICONS.library,
                            label: "Open",
                            onClick: () =>
                              router.push(`/library/${document.id}`),
                          },
                          {
                            icon: ICONS.rename,
                            label: "Rename",
                            onClick: () => {
                              setRenameTarget(document);
                              setRenameValue(document.name);
                            },
                          },
                          {
                            icon: ICONS.moveToProject,
                            label: "Add to project",
                            onClick: () => {
                              setProjectTarget(document);
                              setProjectId(projects.data?.[0]?.id ?? "");
                            },
                          },
                          {
                            icon: ICONS.delete,
                            label: "Delete",
                            danger: true,
                            onClick: () => setDeleteTarget(document),
                          },
                        ]}
                      />
                    </div>
                  </article>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(next) => {
          if (!next) setDeleteTarget(null);
        }}
        title="Delete this document?"
        description="It will be removed from your library."
        confirmLabel="Delete"
        loading={remove.isPending}
        onConfirm={() => {
          if (!deleteTarget) return;
          void remove
            .mutateAsync(deleteTarget.id)
            .then(() => {
              setDeleteTarget(null);
              toast.success("Document deleted.");
            })
            .catch((error: unknown) =>
              toast.error(
                error instanceof Error ? error.message : "Could not delete.",
              ),
            );
        }}
      />

      <FormDialog
        open={Boolean(renameTarget)}
        onOpenChange={(next) => {
          if (!next) setRenameTarget(null);
        }}
        title="Rename document"
      >
        {renameTarget ? (
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              const name = renameValue.trim();
              if (!name) return;
              void rename
                .mutateAsync({ id: renameTarget.id, name })
                .then(() => {
                  setRenameTarget(null);
                  toast.success("Document renamed.");
                })
                .catch((error: unknown) =>
                  toast.error(
                    error instanceof Error
                      ? error.message
                      : "Could not rename.",
                  ),
                );
            }}
          >
            <Input
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
              aria-label="Document name"
              required
              autoFocus
            />
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setRenameTarget(null)}
              >
                Cancel
              </Button>
              <Button type="submit" loading={rename.isPending}>
                Save
              </Button>
            </div>
          </form>
        ) : null}
      </FormDialog>

      <FormDialog
        open={Boolean(projectTarget)}
        onOpenChange={(next) => {
          if (!next) setProjectTarget(null);
        }}
        title="Add to project"
      >
        {!projectTarget ? null : (projects.data ?? []).length === 0 ? (
          <p className="mt-3 text-body text-muted-foreground">
            Create a project first.
          </p>
        ) : (
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!projectId) return;
              void attach
                .mutateAsync({ projectId, documentId: projectTarget.id })
                .then(() => {
                  setProjectTarget(null);
                  toast.success("Added to project.");
                })
                .catch((error: unknown) =>
                  toast.error(
                    error instanceof Error ? error.message : "Could not add.",
                  ),
                );
            }}
          >
            <select
              className="h-10 w-full rounded-md border border-border bg-surface px-3 text-body"
              value={projectId}
              aria-label="Project"
              onChange={(event) => setProjectId(event.target.value)}
            >
              {(projects.data ?? []).map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setProjectTarget(null)}
              >
                Cancel
              </Button>
              <Button type="submit">Add</Button>
            </div>
          </form>
        )}
      </FormDialog>
    </div>
  );
}
