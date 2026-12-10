"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  BookOpen,
  FolderKanban,
  MessageSquareText,
  Plus,
  Settings,
} from "lucide-react";

import { Modal } from "@/components/ui/modal";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import {
  flattenConversations,
  useConversations,
} from "@/features/conversations/queries";
import { useProjects } from "@/features/projects/queries";
import { displayTitle, useConversationTitles } from "@/features/titles/queries";
import { cn } from "@/lib/utils";

export function CommandPalette({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const conversations = useConversations();
  const projects = useProjects();
  const titles = useConversationTitles();
  const loaded = flattenConversations(conversations.data);

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const q = query.trim().toLocaleLowerCase();
  const chatHits = useMemo(
    () =>
      loaded
        .map((conversation) => ({
          ...conversation,
          label: displayTitle(conversation.id, conversation.title, titles.data),
        }))
        .filter((conversation) =>
          q ? conversation.label.toLocaleLowerCase().includes(q) : true,
        )
        .slice(0, 8),
    [loaded, q, titles.data],
  );
  const projectHits = useMemo(
    () =>
      (projects.data ?? [])
        .filter((project) =>
          q ? project.name.toLocaleLowerCase().includes(q) : true,
        )
        .slice(0, 6),
    [projects.data, q],
  );

  function go(href: string) {
    onClose();
    router.push(href);
  }

  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title="Search"
      titleHidden
      align="top"
      className="w-[min(92vw,32rem)]"
      bodyClassName=""
    >
      <input
        autoFocus
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Search chats, projects, and actions"
        className="h-12 w-full border-b border-border bg-transparent px-4 text-body outline-none"
        aria-label="Search workspace"
      />
      <div className="p-1.5 sm:max-h-80 sm:overflow-y-auto">
        <button
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-body hover:bg-hover"
          onClick={() => go("/app")}
        >
          <Plus
            strokeWidth={ICON_STROKE}
            className={ICON_SIZES.menu}
            aria-hidden="true"
          />
          New chat
        </button>
        <button
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-body hover:bg-hover"
          onClick={() => go("/library")}
        >
          <BookOpen
            strokeWidth={ICON_STROKE}
            className={ICON_SIZES.menu}
            aria-hidden="true"
          />
          Library
        </button>
        <button
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-body hover:bg-hover"
          onClick={() => go("/settings/general")}
        >
          <Settings
            strokeWidth={ICON_STROKE}
            className={ICON_SIZES.menu}
            aria-hidden="true"
          />
          Settings
        </button>
        {projectHits.length ? (
          <p className="px-3 pb-1 pt-3 text-label font-semibold uppercase text-muted-foreground">
            Projects
          </p>
        ) : null}
        {projectHits.map((project) => (
          <button
            key={project.id}
            type="button"
            className={cn(
              "flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-body hover:bg-hover",
            )}
            onClick={() => go(`/projects/${project.id}`)}
          >
            <FolderKanban
              strokeWidth={ICON_STROKE}
              className={ICON_SIZES.menu}
              aria-hidden="true"
            />
            <span className="truncate">{project.name}</span>
          </button>
        ))}
        {chatHits.length ? (
          <p className="px-3 pb-1 pt-3 text-label font-semibold uppercase text-muted-foreground">
            Conversations
          </p>
        ) : null}
        {chatHits.map((conversation) => (
          <button
            key={conversation.id}
            type="button"
            className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-body hover:bg-hover"
            onClick={() => go(`/app/c/${conversation.id}`)}
          >
            <MessageSquareText
              strokeWidth={ICON_STROKE}
              className={ICON_SIZES.menu}
              aria-hidden="true"
            />
            <span className="truncate">{conversation.label}</span>
          </button>
        ))}
      </div>
    </Modal>
  );
}
