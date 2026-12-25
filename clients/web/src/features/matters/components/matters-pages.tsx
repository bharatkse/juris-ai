"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  FileText,
  FolderKanban,
  MessageSquare,
  PanelRight,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { FileButton } from "@/components/ui/file-button";
import { InfoTip } from "@/components/ui/info-tip";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Composer } from "@/features/chat/components/composer";
import { MatterCreateDialog } from "@/features/matters/components/matter-create-dialog";
import {
  listMatters,
  MATTER_SORTS,
  type MatterSort,
} from "@/features/matters/format";
import {
  flattenConversations,
  useConversations,
  useCreateConversation,
} from "@/features/conversations/queries";
import { useAddDocument, useDocuments } from "@/features/documents/queries";
import { isPinned } from "@/features/pins/order";
import { usePins, useTogglePin } from "@/features/pins/queries";
import {
  useAttachMatterConversation,
  useAttachMatterDocument,
  useDeleteMatter,
  useMatter,
  useMatterPersistence,
  useMatters,
  useUpdateMatter,
} from "@/features/matters/queries";
import { displayTitle, useConversationTitles } from "@/features/titles/queries";
import { NavIcon } from "@/components/layout/nav-item";
import { COPY } from "@/constants/copy";
import { PAGES } from "@/config/pages";
import { timeAgo } from "@/lib/time-ago";
import { useDocumentTitle } from "@/lib/use-document-title";
import { cn } from "@/lib/utils";
import { ICONS, ICON_SIZES, ICON_STROKE } from "@/config/navigation";

/** 1 column on a phone, then 2 and 3. */
const MATTER_GRID = "grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3";

export function MattersIndex() {
  const matters = useMatters();
  const persistence = useMatterPersistence();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<MatterSort>("activity");
  const all = matters.data ?? [];
  const items = listMatters(all, search, sort);

  return (
    <PageContainer>
      <PageHeader
        {...PAGES.matters}
        info={
          persistence === "local" ? (
            <InfoTip
              label="Where matters are stored"
              text={COPY.matterStorage}
            />
          ) : null
        }
        actions={
          <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
            <Input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search matters"
              aria-label="Search matters"
              className="min-w-0 flex-1 sm:w-56 sm:flex-none"
            />
            <Button type="button" onClick={() => setOpen(true)}>
              <Plus
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              New matter
            </Button>
          </div>
        }
      />

      {all.length > 0 ? (
        <div className="mt-6 flex justify-end">
          <label className="flex items-center gap-2 text-body text-muted-foreground">
            Sort
            <Select
              value={sort}
              aria-label="Sort matters"
              onChange={(event) => setSort(event.target.value as MatterSort)}
            >
              {MATTER_SORTS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </label>
        </div>
      ) : null}

      {matters.isPending ? (
        <div
          className={cn("mt-6", MATTER_GRID)}
          role="status"
          aria-label="Loading matters"
        >
          {Array.from({ length: 6 }, (_, index) => (
            <div
              key={index}
              className="rounded-lg border border-border bg-surface p-4"
            >
              <Skeleton className="h-5 w-2/3" />
              <Skeleton className="mt-2 h-4 w-full" />
              <Skeleton className="mt-4 h-3 w-1/2" />
            </div>
          ))}
        </div>
      ) : matters.error ? (
        <p className="mt-6 text-body">Could not load matters.</p>
      ) : all.length === 0 ? (
        <EmptyState
          className="mt-8"
          icon={ICONS.matters}
          title="No matters yet"
          body="Group chats, instructions and documents in a matter."
          action={
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setOpen(true)}
            >
              Create a matter
            </Button>
          }
        />
      ) : items.length === 0 ? (
        <p className="mt-8 text-body text-muted-foreground">
          No matters match that search.
        </p>
      ) : (
        <ul className={cn("mt-4", MATTER_GRID)} aria-label="Matters">
          {items.map((matter) => (
            <li key={matter.id} className="min-w-0">
              <Link
                href={`/matters/${matter.id}`}
                className="flex h-full flex-col rounded-lg border border-border bg-surface p-4 outline-none transition-[border-color,box-shadow,transform] duration-150 hover:-translate-y-0.5 hover:border-foreground/25 hover:shadow-md focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none motion-reduce:hover:translate-y-0"
              >
                <span className="flex items-center gap-2">
                  <FolderKanban
                    className={cn(
                      ICON_SIZES.inline,
                      "shrink-0 text-muted-foreground",
                    )}
                    strokeWidth={ICON_STROKE}
                    aria-hidden="true"
                  />
                  <span className="truncate font-medium" title={matter.name}>
                    {matter.name}
                  </span>
                </span>
                <span
                  className={cn(
                    "mt-1 truncate text-body",
                    matter.description
                      ? "text-muted-foreground"
                      : "text-muted-foreground/70",
                  )}
                >
                  {matter.description || "No description"}
                </span>
                <span className="mt-auto flex flex-wrap items-center gap-x-3 gap-y-1 pt-4 text-caption text-muted-foreground">
                  <span className="inline-flex items-center gap-1">
                    <FileText
                      className={ICON_SIZES.chip}
                      strokeWidth={ICON_STROKE}
                      aria-hidden="true"
                    />
                    {count(matter.document_ids.length, "document")}
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <MessageSquare
                      className={ICON_SIZES.chip}
                      strokeWidth={ICON_STROKE}
                      aria-hidden="true"
                    />
                    {count(matter.conversation_ids.length, "chat")}
                  </span>
                  <time dateTime={matter.updated_at} className="ml-auto">
                    Active {timeAgo(matter.updated_at)}
                  </time>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <MatterCreateDialog open={open} onOpenChange={setOpen} />
    </PageContainer>
  );
}

function count(value: number, noun: string): string {
  return `${value} ${noun}${value === 1 ? "" : "s"}`;
}

/**
 * The matter's side panel: a column right of the chats from `lg`, which the
 * header's button collapses, and a drawer over the page below it.
 */
function MatterPanel({
  collapsed,
  drawerOpen,
  onCloseDrawer,
  children,
}: {
  collapsed: boolean;
  drawerOpen: boolean;
  onCloseDrawer: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  const onClose = useRef(onCloseDrawer);
  onClose.current = onCloseDrawer;

  // Only on opening: focus moves into the drawer, and Escape closes it.
  useEffect(() => {
    if (!drawerOpen) return;
    const opener =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    closeRef.current?.focus();
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose.current();
    }
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      opener?.focus();
    };
  }, [drawerOpen]);

  return (
    <>
      {drawerOpen ? (
        <button
          type="button"
          aria-label="Dismiss matter details"
          className="fixed inset-0 z-[60] bg-foreground/40 lg:hidden"
          onClick={onCloseDrawer}
        />
      ) : null}
      <aside
        id="matter-panel"
        aria-labelledby={titleId}
        data-matter-panel
        className={cn(
          "fixed inset-y-0 right-0 z-[70] w-full max-w-sm overflow-y-auto border-l border-border bg-background p-4 shadow-lg",
          drawerOpen ? "block" : "hidden",
          "lg:static lg:z-auto lg:w-auto lg:max-w-none lg:overflow-visible lg:border-0 lg:bg-transparent lg:p-0 lg:shadow-none",
          collapsed ? "lg:hidden" : "lg:block",
        )}
      >
        <div className="flex items-center justify-between lg:sr-only">
          <h2 id={titleId} className="text-body font-semibold">
            Matter details
          </h2>
          <Button
            ref={closeRef}
            type="button"
            variant="ghost"
            size="icon"
            className="size-8 lg:hidden"
            aria-label="Close matter details"
            onClick={onCloseDrawer}
          >
            <X
              className={ICON_SIZES.inline}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
          </Button>
        </div>
        <div className="mt-4 space-y-8 lg:mt-0">{children}</div>
      </aside>
    </>
  );
}

export function MatterDetail({ matterId }: { matterId: string }) {
  const matter = useMatter(matterId);
  const update = useUpdateMatter();
  const remove = useDeleteMatter();
  const attachChat = useAttachMatterConversation();
  const attachDoc = useAttachMatterDocument();
  const createConversation = useCreateConversation();
  const conversations = useConversations();
  const titles = useConversationTitles();
  const documents = useDocuments();
  const addDocument = useAddDocument();
  const pins = usePins();
  const togglePin = useTogglePin();
  const persistence = useMatterPersistence();
  const router = useRouter();
  const [instructions, setInstructions] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [panelCollapsed, setPanelCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const creatingChat = useRef(false);
  useDocumentTitle(matter.data?.name);

  if (matter.isPending) {
    return (
      <PageContainer>
        <Skeleton className="h-10 w-64" />
      </PageContainer>
    );
  }
  if (matter.error || !matter.data) {
    return (
      <PageContainer>
        <h1 className="text-h1 font-semibold">Matter not found</h1>
        <Link
          href="/matters"
          className="mt-3 inline-block text-body text-primary"
        >
          Back to matters
        </Link>
      </PageContainer>
    );
  }

  const data = matter.data;
  function closeDrawer() {
    setDrawerOpen(false);
  }
  const instructionValue = instructions ?? data.instructions;
  const loaded = flattenConversations(conversations.data);
  const chats = loaded.filter((item) =>
    data.conversation_ids.includes(item.id),
  );
  const knowledge = (documents.data ?? []).filter((item) =>
    data.document_ids.includes(item.id),
  );
  const pinned = isPinned(pins.data ?? [], { type: "matter", id: data.id });

  return (
    <PageContainer>
      <PageHeader
        title={data.name}
        description={data.description || undefined}
        above={
          <div className="mb-1 flex items-center gap-2 text-muted-foreground">
            <FolderKanban
              className={ICON_SIZES.inline}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            <Link href="/matters" className="text-body hover:underline">
              {PAGES.matters.title}
            </Link>
          </div>
        }
        info={
          persistence === "local" ? (
            <InfoTip
              label="Where matters are stored"
              text={COPY.matterStorage}
            />
          ) : null
        }
        actions={
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="hidden lg:inline-flex"
              aria-controls="matter-panel"
              aria-expanded={!panelCollapsed}
              onClick={() => setPanelCollapsed((value) => !value)}
            >
              <PanelRight
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              {panelCollapsed ? "Show details" : "Hide details"}
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="lg:hidden"
              aria-controls="matter-panel"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen(true)}
            >
              <PanelRight
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
              Details
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                void togglePin.mutateAsync({ type: "matter", id: data.id })
              }
            >
              {pinned ? "Unpin" : "Pin"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="Delete matter"
              onClick={() => setConfirmDelete(true)}
            >
              <Trash2
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
            </Button>
          </div>
        }
      />

      <div
        className={cn(
          "mt-8 grid grid-cols-1 gap-8",
          !panelCollapsed && "lg:grid-cols-[minmax(0,1fr)_18rem]",
        )}
      >
        <section className="min-w-0">
          <h2 className="text-body font-semibold">Chats</h2>
          {chats.length === 0 ? (
            <p className="mt-3 text-body text-muted-foreground">
              No chats in this matter yet.
            </p>
          ) : (
            <ul className="mt-3 space-y-1">
              {chats.map((conversation) => (
                <li key={conversation.id}>
                  <Link
                    href={`/app/c/${conversation.id}`}
                    className="block rounded-md px-2 py-2 text-body hover:bg-hover"
                  >
                    {displayTitle(
                      conversation.id,
                      conversation.title,
                      titles.data,
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <div className="mt-4">
            <Composer
              sending={createConversation.isPending}
              centered
              inset={false}
              onSend={async ({ message }) => {
                if (creatingChat.current) return false;
                creatingChat.current = true;
                try {
                  const conversation = await createConversation.mutateAsync(
                    message.slice(0, 80) || data.name,
                  );
                  await attachChat.mutateAsync({
                    matterId: data.id,
                    conversationId: conversation.id,
                  });
                  const params = new URLSearchParams();
                  if (message) params.set("prompt", message);
                  router.replace(
                    `/app/c/${encodeURIComponent(conversation.id)}?${params.toString()}`,
                  );
                  return true;
                } catch (error) {
                  creatingChat.current = false;
                  throw error;
                }
              }}
            />
          </div>
        </section>

        <MatterPanel
          collapsed={panelCollapsed}
          drawerOpen={drawerOpen}
          onCloseDrawer={closeDrawer}
        >
          <section>
            <h2 className="text-body font-semibold">Instructions</h2>
            <Textarea
              className="mt-2"
              rows={5}
              value={instructionValue}
              onChange={(event) => setInstructions(event.target.value)}
              aria-label="Matter instructions"
            />
            <Button
              type="button"
              size="sm"
              className="mt-2"
              disabled={instructionValue === data.instructions}
              onClick={() =>
                void update
                  .mutateAsync({
                    id: data.id,
                    draft: { instructions: instructionValue },
                  })
                  .then(() => toast.success("Instructions saved."))
              }
            >
              Save instructions
            </Button>
          </section>

          <section>
            <h2 className="text-body font-semibold">Knowledge</h2>
            <div className="mt-2 flex flex-wrap gap-2">
              <FileButton
                variant="outline"
                size="sm"
                inputLabel="Upload to this matter"
                onFile={(file) => {
                  void addDocument
                    .mutateAsync({
                      name: file.name,
                      mime: file.type || "application/octet-stream",
                      size: file.size,
                    })
                    .then((doc) =>
                      attachDoc.mutateAsync({
                        matterId: data.id,
                        documentId: doc.id,
                      }),
                    );
                }}
              >
                <NavIcon icon={ICONS.upload} size="inline" />
                Upload
              </FileButton>
              {(documents.data ?? [])
                .filter((doc) => !data.document_ids.includes(doc.id))
                .map((doc) => (
                  <Button
                    key={doc.id}
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      void attachDoc.mutateAsync({
                        matterId: data.id,
                        documentId: doc.id,
                      })
                    }
                  >
                    Attach {doc.name}
                  </Button>
                ))}
            </div>
            {knowledge.length === 0 ? (
              <p className="mt-3 text-body text-muted-foreground">
                No documents yet.
              </p>
            ) : (
              <ul className="mt-3 space-y-2">
                {knowledge.map((doc) => (
                  <li
                    key={doc.id}
                    className="flex items-center justify-between rounded-md border border-border px-3 py-2 text-body"
                  >
                    <span>{doc.name}</span>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() =>
                        void attachDoc.mutateAsync({
                          matterId: data.id,
                          documentId: doc.id,
                          remove: true,
                        })
                      }
                    >
                      Remove
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </MatterPanel>
      </div>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this matter?"
        description="Chats and documents in this matter won't be deleted."
        confirmLabel="Delete matter"
        loading={remove.isPending}
        onConfirm={async () => {
          await remove.mutateAsync(data.id);
          router.push("/matters");
        }}
      />
    </PageContainer>
  );
}
