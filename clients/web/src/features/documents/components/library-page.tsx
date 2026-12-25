"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { NavIcon } from "@/components/layout/nav-item";
import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { RowMenu } from "@/components/layout/row-menu";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormDialog } from "@/components/ui/form-dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { FileButton } from "@/components/ui/file-button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ICONS, ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { PAGES } from "@/config/pages";
import { useCurrentUser } from "@/features/auth/use-current-user";
import { DocumentThumbnail } from "@/features/documents/components/document-thumbnail";
import {
  fileTypeLabel,
  filterByType,
  filterDocuments,
  formatBytes,
  formatUploadDate,
  sortDocuments,
  typeFilters,
  type LibraryLayout,
  type LibrarySort,
} from "@/features/documents/format";
import {
  useAddDocument,
  useDocuments,
  useDownloadDocument,
  useRemoveDocument,
  useRenameDocument,
} from "@/features/documents/queries";
import type {
  IngestionStatus,
  LibraryDocument,
} from "@/features/documents/types";
import {
  useAttachMatterDocument,
  useMatters,
} from "@/features/matters/queries";
import {
  readVersioned,
  userStoreKey,
  writeVersioned,
  browserStorage,
} from "@/lib/local-store";
import { timeAgo } from "@/lib/time-ago";
import { cn } from "@/lib/utils";

const LAYOUT_FEATURE = "library-layout";
/** Cards shown at first, and added by each "Show more". */
export const LIBRARY_PAGE_SIZE = 24;
/** 1 column on a phone, then 2, 3 and 4. */
const GRID_COLUMNS = "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4";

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
  const matters = useMatters();
  const attach = useAttachMatterDocument();
  const [layout, setLayout] = useState<LibraryLayout>("grid");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<LibrarySort>("recent");
  const [type, setType] = useState<string | null>(null);
  const [shown, setShown] = useState(LIBRARY_PAGE_SIZE);
  const download = useDownloadDocument();
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [renameTarget, setRenameTarget] = useState<LibraryDocument | null>(
    null,
  );
  const [renameValue, setRenameValue] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<LibraryDocument | null>(
    null,
  );
  const [matterTarget, setMatterTarget] = useState<LibraryDocument | null>(
    null,
  );
  const [matterId, setMatterId] = useState("");

  useEffect(() => {
    setLayout(readLayout(user.data?.id));
  }, [user.data?.id]);

  function persistLayout(next: LibraryLayout) {
    setLayout(next);
    const storage = browserStorage();
    if (!storage || !user.data?.id) return;
    writeVersioned(storage, userStoreKey(user.data.id, LAYOUT_FEATURE), next);
  }

  function upload(file: File) {
    void add
      .mutateAsync({
        name: file.name,
        mime: file.type || "application/octet-stream",
        size: file.size,
        file,
      })
      .catch((error: unknown) =>
        toast.error(
          error instanceof Error ? error.message : "Could not upload.",
        ),
      );
  }

  const all = documents.data ?? [];
  const types = typeFilters(all);
  // A type that is gone (its last file deleted) falls back to all.
  const activeType = types.some((item) => item.label === type) ? type : null;
  const items = sortDocuments(
    filterByType(filterDocuments(all, search), activeType),
    sort,
  );
  const visible = items.slice(0, shown);

  // A new search, filter or sort starts from the first page again.
  useEffect(() => {
    setShown(LIBRARY_PAGE_SIZE);
  }, [search, activeType, sort]);

  function save(document: LibraryDocument) {
    void download(document)
      .then((saved) => {
        if (!saved) toast.error("Download isn't available yet.");
      })
      .catch(() => toast.error("Could not download."));
  }

  return (
    <PageContainer>
      <PageHeader
        {...PAGES.library}
        actions={
          <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
            <Input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search documents"
              aria-label="Search documents"
              className="min-w-0 flex-1 sm:w-64 sm:flex-none"
            />
            <FileButton
              inputLabel="Upload"
              loading={add.isPending}
              onFile={upload}
            >
              {add.isPending ? null : (
                <NavIcon icon={ICONS.upload} size="inline" />
              )}
              {add.isPending ? "Uploading…" : "Upload"}
            </FileButton>
          </div>
        }
      />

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
        {types.length > 1 ? (
          <div
            className="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label="Filter by type"
          >
            {[{ label: null, count: all.length }, ...types].map((item) => {
              const pressed = activeType === item.label;
              return (
                <button
                  key={item.label ?? "all"}
                  type="button"
                  aria-pressed={pressed}
                  onClick={() => setType(item.label)}
                  className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-body transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    pressed
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-border bg-surface text-foreground hover:bg-hover",
                  )}
                >
                  {item.label ?? "All"}
                  <span
                    className={cn(
                      "text-caption",
                      pressed
                        ? "text-primary-foreground/80"
                        : "text-muted-foreground",
                    )}
                  >
                    {item.count}
                  </span>
                </button>
              );
            })}
          </div>
        ) : null}
        <label className="ml-auto flex items-center gap-2 text-body text-muted-foreground">
          Sort
          <Select
            value={sort}
            aria-label="Sort documents"
            onChange={(event) => setSort(event.target.value as LibrarySort)}
          >
            <option value="recent">Recent</option>
            <option value="name">Name</option>
          </Select>
        </label>
        <div
          className="inline-flex h-10 items-center gap-0.5 rounded-md border border-border bg-surface p-[3px]"
          role="group"
          aria-label="Library layout"
        >
          {(
            [
              { value: "grid", label: "Grid", icon: ICONS.grid },
              { value: "list", label: "List", icon: ICONS.list },
            ] as const
          ).map((option) => (
            <Button
              key={option.value}
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={option.label}
              aria-pressed={layout === option.value}
              onClick={() => persistLayout(option.value)}
            >
              <NavIcon icon={option.icon} size="menu" />
            </Button>
          ))}
        </div>
      </div>

      {documents.isPending ? (
        <div
          className={cn("mt-6 grid gap-4", GRID_COLUMNS)}
          role="status"
          aria-label="Loading library"
        >
          {Array.from({ length: 8 }, (_, index) => (
            <div
              key={index}
              className="rounded-lg border border-border bg-surface p-3"
            >
              <Skeleton className="aspect-[4/3]" />
              <Skeleton className="mt-3 h-4 w-3/4" />
              <Skeleton className="mt-2 h-3 w-1/2" />
            </div>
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
      ) : all.length === 0 ? (
        <EmptyState
          className="mt-8"
          icon={ICONS.library}
          title="No documents yet"
          body="Upload a file to keep it in your library."
          action={
            <FileButton
              variant="outline"
              size="sm"
              inputLabel="Upload a document"
              loading={add.isPending}
              onFile={upload}
            >
              Upload
            </FileButton>
          }
        />
      ) : items.length === 0 ? (
        <p className="mt-8 text-body text-muted-foreground">
          No documents match that search.
        </p>
      ) : (
        <>
          <ul
            aria-label="Documents"
            className={cn(
              "mt-6",
              layout === "grid" && cn("grid gap-4", GRID_COLUMNS),
              layout === "list" && "flex flex-col gap-3",
            )}
          >
            {visible.map((document) => {
              const status = document.status ?? "ready";
              return (
                <li key={document.id} className="min-w-0">
                  <article
                    className={cn(
                      "group relative rounded-lg border border-border bg-surface transition-[border-color,box-shadow,transform] duration-150 focus-within:border-foreground/25 hover:border-foreground/25 hover:shadow-md motion-reduce:transition-none",
                      layout === "grid" &&
                        "hover:-translate-y-0.5 motion-reduce:hover:translate-y-0",
                      layout === "list" && "flex items-center gap-3 p-2",
                      layout === "grid" && "flex h-full flex-col",
                    )}
                  >
                    <Link
                      href={`/library/${document.id}`}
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
                        <p
                          className={cn(
                            "line-clamp-2 text-body font-medium",
                            layout === "grid" && "pr-8",
                          )}
                          title={document.name}
                        >
                          {document.name}
                        </p>
                        <p className="mt-1 flex flex-wrap items-center gap-2 text-caption text-muted-foreground">
                          <span className="rounded-md border border-border px-1.5 py-0.5">
                            {fileTypeLabel(document.mime, document.name)}
                          </span>
                          <span>{formatBytes(document.size)}</span>
                          <time
                            dateTime={document.created_at}
                            title={formatUploadDate(document.created_at)}
                          >
                            Added {timeAgo(document.created_at)}
                          </time>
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
                        "absolute right-2 top-2 z-10",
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
                            icon: ICONS.download,
                            label: "Download",
                            onClick: () => save(document),
                          },
                          {
                            icon: ICONS.moveToMatter,
                            label: "Add to matter",
                            onClick: () => {
                              setMatterTarget(document);
                              setMatterId(matters.data?.[0]?.id ?? "");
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
          {items.length > visible.length ? (
            <div className="mt-6 flex justify-center">
              <Button
                type="button"
                variant="outline"
                onClick={() => setShown((count) => count + LIBRARY_PAGE_SIZE)}
              >
                Show more ({items.length - visible.length})
              </Button>
            </div>
          ) : null}
        </>
      )}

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
        open={Boolean(matterTarget)}
        onOpenChange={(next) => {
          if (!next) setMatterTarget(null);
        }}
        title="Add to matter"
      >
        {!matterTarget ? null : (matters.data ?? []).length === 0 ? (
          <p className="mt-3 text-body text-muted-foreground">
            Create a matter first.
          </p>
        ) : (
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!matterId) return;
              void attach
                .mutateAsync({ matterId, documentId: matterTarget.id })
                .then(() => {
                  setMatterTarget(null);
                  toast.success("Added to matter.");
                })
                .catch((error: unknown) =>
                  toast.error(
                    error instanceof Error ? error.message : "Could not add.",
                  ),
                );
            }}
          >
            <Select
              className="w-full"
              value={matterId}
              aria-label="Matter"
              onChange={(event) => setMatterId(event.target.value)}
            >
              {(matters.data ?? []).map((matter) => (
                <option key={matter.id} value={matter.id}>
                  {matter.name}
                </option>
              ))}
            </Select>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setMatterTarget(null)}
              >
                Cancel
              </Button>
              <Button type="submit">Add</Button>
            </div>
          </form>
        )}
      </FormDialog>
    </PageContainer>
  );
}
