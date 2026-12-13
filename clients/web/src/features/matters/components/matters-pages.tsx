"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FolderKanban, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { FileButton } from "@/components/ui/file-button";
import { InfoTip } from "@/components/ui/info-tip";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Composer } from "@/features/chat/components/composer";
import { MatterCreateDialog } from "@/features/matters/components/matter-create-dialog";
import {
  flattenConversations,
  useConversations,
  useCreateConversation,
} from "@/features/conversations/queries";
import {
  useAddDocument,
  useDocuments,
} from "@/features/documents/queries";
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
import { ICONS, ICON_SIZES, ICON_STROKE } from "@/config/navigation";

export function MattersIndex() {
  const matters = useMatters();
  const persistence = useMatterPersistence();
  const [open, setOpen] = useState(false);

  return (
    <div className="mx-auto h-full w-full max-w-3xl overflow-y-auto px-4 py-8 sm:px-8">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-1">
            <h1 className="text-h1 font-semibold">Matters</h1>
            {persistence === "local" ? (
              <InfoTip label="Where matters are stored" text={COPY.matterStorage} />
            ) : null}
          </div>
          <p className="mt-2 text-body text-muted-foreground">
            Group chats, instructions, and knowledge.
          </p>
        </div>
        <Button type="button" onClick={() => setOpen(true)}>
          <Plus
            className={ICON_SIZES.inline}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          New matter
        </Button>
      </div>

      {matters.isPending ? (
        <div className="mt-6 space-y-3">
          <Skeleton className="h-24" />
          <Skeleton className="h-24" />
        </div>
      ) : matters.error ? (
        <p className="mt-6 text-body">Could not load matters.</p>
      ) : (matters.data ?? []).length === 0 ? (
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
      ) : (
        <ul className="mt-6 space-y-3">
          {(matters.data ?? []).map((matter) => (
            <li key={matter.id}>
              <Link
                href={`/matters/${matter.id}`}
                className="block rounded-lg border border-border bg-surface p-4 hover:bg-hover"
              >
                <p className="font-medium">{matter.name}</p>
                {matter.description ? (
                  <p className="mt-1 text-body text-muted-foreground">
                    {matter.description}
                  </p>
                ) : null}
                <p className="mt-2 text-caption text-muted-foreground">
                  {matter.conversation_ids.length} chats ·{" "}
                  {matter.document_ids.length} documents
                </p>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <MatterCreateDialog open={open} onOpenChange={setOpen} />
    </div>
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
  const creatingChat = useRef(false);

  if (matter.isPending) {
    return (
      <div className="p-8">
        <Skeleton className="h-10 w-64" />
      </div>
    );
  }
  if (matter.error || !matter.data) {
    return (
      <div className="p-8">
        <h1 className="text-h1 font-semibold">Matter not found</h1>
        <Link
          href="/matters"
          className="mt-3 inline-block text-body text-primary"
        >
          Back to matters
        </Link>
      </div>
    );
  }

  const data = matter.data;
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
    <div className="mx-auto h-full w-full max-w-3xl overflow-y-auto px-4 py-8 sm:px-8">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="mb-1 flex items-center gap-2 text-muted-foreground">
            <FolderKanban
              className={ICON_SIZES.inline}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
            <Link href="/matters" className="text-body hover:underline">
              Matters
            </Link>
          </div>
          <div className="flex items-center gap-1">
            <h1 className="text-h1 font-semibold">{data.name}</h1>
            {persistence === "local" ? (
              <InfoTip label="Where matters are stored" text={COPY.matterStorage} />
            ) : null}
          </div>
          {data.description ? (
            <p className="mt-2 text-body text-muted-foreground">
              {data.description}
            </p>
          ) : null}
        </div>
        <div className="flex gap-2">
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
      </div>

      <section className="mt-8">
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

      <section className="mt-8">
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

      <section className="mt-8">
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

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this matter?"
        description="Chats are not deleted. Only the matter grouping on this device is removed."
        confirmLabel="Delete matter"
        loading={remove.isPending}
        onConfirm={async () => {
          await remove.mutateAsync(data.id);
          router.push("/matters");
        }}
      />
    </div>
  );
}
