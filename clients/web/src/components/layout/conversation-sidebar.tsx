"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { ChevronDown, ChevronUp, PanelLeft, RefreshCw, X } from "lucide-react";
import { toast } from "sonner";

import { Wordmark } from "@/components/brand/logo";
import { LogoMark } from "@/components/brand/logo-mark";
import { ConversationRow } from "@/components/layout/conversation-row";
import { MatterRow } from "@/components/layout/matter-row";
import {
  NAV_ICON_SLOT,
  NAV_LABEL_CLASS,
  NavItem,
  navRowClass,
} from "@/components/layout/nav-item";
import { SidebarSection } from "@/components/layout/sidebar-section";
import { ProfileMenu } from "@/components/layout/profile-menu";
import { useRailTooltip } from "@/components/layout/rail-tooltip";
import {
  dialogOpen,
  openWorkspaceSearch,
} from "@/components/layout/workspace-hotkeys";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormDialog } from "@/components/ui/form-dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ICONS,
  ICON_SIZES,
  ICON_STROKE,
  SIDEBAR_SECTIONS,
  WORK_NAV,
} from "@/config/navigation";
import {
  SIDEBAR_HISTORY_EXPANDED_FEATURE,
  SIDEBAR_HISTORY_PREVIEW_COUNT,
} from "@/config/sidebar";
import { COPY, deleteChatDescription } from "@/constants/copy";
import { defaultCapabilities } from "@/features/auth/capabilities";
import { useCapabilities } from "@/features/capabilities/queries";
import { sortByUpdated } from "@/features/chambers/activity";
import {
  flattenConversations,
  isListedConversation,
  useArchiveConversation,
  useConversations,
} from "@/features/conversations/queries";
import { isPinned, movePin, type PinItem } from "@/features/pins/order";
import { usePins, useReorderPins, useTogglePin } from "@/features/pins/queries";
import {
  useAttachMatterConversation,
  useMatters,
} from "@/features/matters/queries";
import {
  displayTitle,
  useConversationTitles,
  useSetConversationTitle,
} from "@/features/titles/queries";
import { userStoreKey } from "@/lib/local-store";
import { useMediaQuery } from "@/lib/use-media-query";
import type { Conversation, User } from "@/types/api";
import { groupByDate } from "@/features/conversations/date-groups";
import { cn } from "@/lib/utils";

function ConversationListSkeleton() {
  return (
    <div className="space-y-1 px-2.5" aria-label="Loading conversations">
      {[68, 82, 58, 74].map((width) => (
        <div className="flex h-9 items-center" key={width}>
          <Skeleton className="h-3" style={{ width: `${width}%` }} />
        </div>
      ))}
    </div>
  );
}

function readHistoryExpanded(userId?: string): boolean {
  try {
    const key = userId
      ? userStoreKey(userId, SIDEBAR_HISTORY_EXPANDED_FEATURE)
      : `juris:anonymous:${SIDEBAR_HISTORY_EXPANDED_FEATURE}`;
    return globalThis.sessionStorage?.getItem(key) === "1";
  } catch {
    return false;
  }
}

function writeHistoryExpanded(userId: string | undefined, expanded: boolean) {
  try {
    const key = userId
      ? userStoreKey(userId, SIDEBAR_HISTORY_EXPANDED_FEATURE)
      : `juris:anonymous:${SIDEBAR_HISTORY_EXPANDED_FEATURE}`;
    if (expanded) globalThis.sessionStorage?.setItem(key, "1");
    else globalThis.sessionStorage?.removeItem(key);
  } catch {
    /* private mode */
  }
}

export function ConversationSidebar({
  open,
  collapsed,
  onClose,
  onToggleCollapsed,
  user,
  userLoading,
}: {
  open: boolean;
  collapsed: boolean;
  onClose: () => void;
  onToggleCollapsed: () => void;
  user?: User;
  userLoading: boolean;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const capabilities = useCapabilities();
  const conversations = useConversations();
  const archiveConversation = useArchiveConversation();
  const titles = useConversationTitles();
  const setTitle = useSetConversationTitle();
  const pins = usePins();
  const togglePin = useTogglePin();
  const reorderPins = useReorderPins();
  const matters = useMatters();
  const attachToMatter = useAttachMatterConversation();
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [pinMenuFor, setPinMenuFor] = useState<string | null>(null);
  const [archiveTarget, setArchiveTarget] = useState<Conversation | null>(null);
  const [renameTarget, setRenameTarget] = useState<Conversation | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [moveTarget, setMoveTarget] = useState<Conversation | null>(null);
  const [moveMatterId, setMoveMatterId] = useState("");
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [historyExpanded, setHistoryExpanded] = useState(false);
  const [newChatPending, setNewChatPending] = useState(false);
  const asideRef = useRef<HTMLElement>(null);
  const historyRef = useRef<HTMLElement>(null);
  const scrollTimer = useRef<number | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  // Below md the sidebar is an off-canvas drawer: inert while closed, so Tab
  // never lands on links that are off screen.
  const mobile = useMediaQuery("(max-width: 767px)");
  const railTooltip = useRailTooltip(collapsed && !mobile);

  const pinItems = pins.data ?? [];
  const pinnedConversationIds = new Set(
    pinItems.filter((pin) => pin.type === "conversation").map((pin) => pin.id),
  );
  const allListed = flattenConversations(conversations.data).filter(
    isListedConversation,
  );
  const loaded = allListed.filter(
    (conversation) => !pinnedConversationIds.has(conversation.id),
  );
  const newestFirst = sortByUpdated(loaded);
  const visibleConversations = historyExpanded
    ? newestFirst
    : newestFirst.slice(0, SIDEBAR_HISTORY_PREVIEW_COUNT);
  const canToggleHistory =
    loaded.length > SIDEBAR_HISTORY_PREVIEW_COUNT ||
    Boolean(conversations.hasNextPage);
  const rail = collapsed;

  function titleOf(conversation: Conversation): string {
    return displayTitle(conversation.id, conversation.title, titles.data);
  }

  function conversationById(id: string): Conversation | undefined {
    return allListed.find((item) => item.id === id);
  }

  useEffect(() => {
    setHistoryExpanded(readHistoryExpanded(user?.id));
  }, [user?.id]);

  // Drawer focus: move in on open, return to the opener on close.
  useEffect(() => {
    if (!mobile) return;
    if (open) {
      returnFocusRef.current = document.activeElement as HTMLElement | null;
      asideRef.current
        ?.querySelector<HTMLElement>(
          'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
        )
        ?.focus();
      return;
    }
    const target = returnFocusRef.current;
    returnFocusRef.current = null;
    if (target?.isConnected) target.focus();
  }, [open, mobile]);

  useEffect(() => {
    if (!open) return;

    function onKey(event: KeyboardEvent) {
      // A modal (rename, delete, search) owns the keyboard while it is open.
      if (dialogOpen()) return;
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !asideRef.current) return;
      const nodes = asideRef.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex="-1"])',
      );
      if (nodes.length === 0) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  async function archiveSelected() {
    if (!archiveTarget) return;
    try {
      const maySend = await archiveConversation.mutateAsync(archiveTarget.id);
      if (pathname === `/app/c/${archiveTarget.id}`) {
        router.replace("/app");
      }
      if (maySend) {
        toast.warning("Conversation deleted.", {
          description: COPY.deletedChatMaySend,
          duration: Number.POSITIVE_INFINITY,
          closeButton: true,
        });
      } else {
        toast.success("Conversation deleted.");
      }
      setArchiveTarget(null);
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : "Could not delete conversation.",
      );
    }
  }

  function handleWorkItem(id: (typeof WORK_NAV)[number]["id"]) {
    if (id === "new-chat") {
      setNewChatPending(true);
      window.setTimeout(() => setNewChatPending(false), 400);
      onClose();
      return;
    }
    if (id === "search") {
      openWorkspaceSearch();
    }
    onClose();
  }

  function setExpanded(next: boolean) {
    setHistoryExpanded(next);
    writeHistoryExpanded(user?.id, next);
  }

  function onHistoryScroll() {
    const node = historyRef.current;
    if (!node) return;
    node.dataset.scrolling = "true";
    if (scrollTimer.current != null) window.clearTimeout(scrollTimer.current);
    scrollTimer.current = window.setTimeout(() => {
      if (historyRef.current) delete historyRef.current.dataset.scrolling;
    }, 700);
    if (!historyExpanded) return;
    if (node.scrollHeight - node.scrollTop - node.clientHeight > 96) return;
    if (conversations.hasNextPage && !conversations.isFetchingNextPage) {
      void conversations.fetchNextPage();
    }
  }

  return (
    <>
      <button
        type="button"
        aria-label="Close navigation"
        className={cn(
          "fixed inset-0 z-40 bg-foreground/40 transition-opacity duration-fast md:hidden",
          open ? "opacity-100" : "pointer-events-none opacity-0",
        )}
        onClick={onClose}
      />
      <aside
        ref={asideRef}
        id="conversation-sidebar"
        className={cn(
          "fixed inset-y-0 left-0 z-50 flex h-dvh min-h-0 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[transform,width] duration-fast md:static md:z-auto",
          rail ? "md:w-sidebar-rail" : "md:w-sidebar",
          open
            ? "w-sidebar translate-x-0"
            : "-translate-x-full md:translate-x-0",
        )}
        aria-label="Workspace navigation"
        inert={mobile && !open ? true : undefined}
        {...railTooltip.handlers}
      >
        <div className="flex h-12 shrink-0 items-center gap-1 px-2">
          <Link
            href="/app"
            onClick={onClose}
            aria-label="Juris AI workspace"
            className={cn(
              navRowClass(false, false),
              "flex-1",
              rail && "md:hidden",
            )}
          >
            <span className={NAV_ICON_SLOT} aria-hidden="true">
              <LogoMark size={20} variant="compact" decorative />
            </span>
            <span className={NAV_LABEL_CLASS}>
              <Wordmark size="sm" />
            </span>
          </Link>
          {rail ? (
            // Collapsed rail (desktop only): the mark is the expand control.
            <button
              type="button"
              onClick={onToggleCollapsed}
              aria-label="Expand sidebar"
              aria-expanded={false}
              aria-controls="conversation-sidebar"
              data-rail-tip="Juris AI"
              className={cn(
                navRowClass(false, true),
                "hidden shrink-0 md:flex",
              )}
            >
              <span className={NAV_ICON_SLOT} aria-hidden="true">
                <LogoMark size={20} variant="compact" decorative />
              </span>
            </button>
          ) : null}
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="size-10 shrink-0 md:hidden"
            onClick={onClose}
            aria-label="Close sidebar"
          >
            <X
              className={ICON_SIZES.nav}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
          </Button>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className={cn(
              "hidden size-10 shrink-0 md:inline-flex",
              rail && "md:hidden",
            )}
            onClick={onToggleCollapsed}
            aria-label="Collapse sidebar"
            aria-expanded
            aria-controls="conversation-sidebar"
            title="Collapse sidebar (⌘B)"
          >
            <PanelLeft
              className={ICON_SIZES.nav}
              strokeWidth={ICON_STROKE}
              aria-hidden="true"
            />
          </Button>
        </div>

        <div className="shrink-0 space-y-0.5 px-2">
          {WORK_NAV.map((item) => (
            <NavItem
              key={item.id}
              navId={item.id}
              icon={ICONS[item.icon]}
              label={item.label}
              href={item.href}
              active={item.match(pathname)}
              collapsed={rail}
              loading={item.id === "new-chat" && newChatPending}
              onClick={() => handleWorkItem(item.id)}
            />
          ))}
        </div>

        {rail ? (
          <div className="hidden shrink-0 space-y-0.5 px-2 md:block">
            <div
              className="mx-2 my-1 h-px bg-sidebar-border"
              role="separator"
            />
            {/* The rail has no room for the pinned list: expand to show it. */}
            <NavItem
              icon={ICONS.pinned}
              label="Pinned"
              collapsed
              onClick={onToggleCollapsed}
            />
          </div>
        ) : null}

        <div className={cn(rail && "md:hidden")}>
          <SidebarSection
            label={SIDEBAR_SECTIONS.pinned.label}
            icon={ICONS.pinned}
            collapsible
            storageKey={`${SIDEBAR_SECTIONS.pinned.id}:${user?.id ?? "anonymous"}`}
          >
            {pinItems.length === 0 ? (
              <p className="truncate px-2.5 py-2 text-caption text-sidebar-muted">
                Pin items from their … menu
              </p>
            ) : (
              <ul className="space-y-0.5">
                {pinItems.map((pin, index) => {
                  const conversation =
                    pin.type === "conversation"
                      ? conversationById(pin.id)
                      : undefined;
                  const matter =
                    pin.type === "matter"
                      ? matters.data?.find((item) => item.id === pin.id)
                      : undefined;
                  const pinKey = `${pin.type}:${pin.id}`;
                  const moveActions = [
                    {
                      icon: ICONS.unpin,
                      label: "Unpin",
                      onClick: () => {
                        void togglePin.mutateAsync(pin);
                      },
                    },
                    {
                      icon: ChevronUp,
                      label: "Move up",
                      disabled: index === 0,
                      onClick: () => {
                        void reorderPins.mutateAsync(
                          movePin(pinItems, index, index - 1),
                        );
                      },
                    },
                    {
                      icon: ChevronDown,
                      label: "Move down",
                      disabled: index === pinItems.length - 1,
                      onClick: () => {
                        void reorderPins.mutateAsync(
                          movePin(pinItems, index, index + 1),
                        );
                      },
                    },
                  ];
                  return (
                    <li
                      key={pinKey}
                      draggable
                      onDragStart={() => setDragIndex(index)}
                      onDragOver={(event) => event.preventDefault()}
                      onDrop={() => {
                        if (dragIndex === null) return;
                        void reorderPins.mutateAsync(
                          movePin(pinItems, dragIndex, index),
                        );
                        setDragIndex(null);
                      }}
                    >
                      {pin.type === "matter" ? (
                        <MatterRow
                          matter={{
                            id: pin.id,
                            name: matter?.name ?? "Matter",
                          }}
                          active={pathname === `/matters/${pin.id}`}
                          onClick={onClose}
                          actions={moveActions}
                        />
                      ) : (
                        <ConversationRow
                          href={`/app/c/${pin.id}`}
                          title={
                            conversation
                              ? titleOf(conversation)
                              : "Conversation"
                          }
                          active={pathname === `/app/c/${pin.id}`}
                          onClick={onClose}
                          menuOpen={pinMenuFor === pinKey}
                          onMenuOpenChange={(next) =>
                            setPinMenuFor(next ? pinKey : null)
                          }
                          actions={moveActions}
                        />
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </SidebarSection>
        </div>

        <SidebarSection
          label={SIDEBAR_SECTIONS.chats.label}
          collapsible={false}
          fill
          className={cn(rail && "md:hidden")}
        >
          <nav
            ref={historyRef}
            className="sidebar-scroll min-h-0 flex-1 overflow-y-auto overflow-x-hidden pb-2"
            aria-label="Conversation history"
            onScroll={onHistoryScroll}
          >
            {conversations.isPending ? (
              <ConversationListSkeleton />
            ) : conversations.isError && !conversations.data ? (
              <div className="mx-1 rounded-lg border border-danger/35 bg-danger/10 px-4 py-5 text-center">
                <p className="text-body font-medium">
                  Could not load conversations
                </p>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="mt-2"
                  onClick={() => conversations.refetch()}
                >
                  <RefreshCw
                    className={ICON_SIZES.inline}
                    strokeWidth={ICON_STROKE}
                    aria-hidden="true"
                  />
                  Retry
                </Button>
              </div>
            ) : loaded.length === 0 ? (
              <div className="flex flex-col items-center px-2.5 py-7 text-center">
                <p className="mt-3 text-body font-medium">No threads yet</p>
                <p className="mt-1 text-caption leading-5 text-sidebar-muted">
                  Start your first research thread.
                </p>
              </div>
            ) : (
              <div className="space-y-0.5">
                {groupByDate(visibleConversations).map((group) => (
                  <div
                    key={group.label}
                    role="group"
                    aria-label={group.label}
                    className="space-y-0.5"
                  >
                    <h3 className="px-2.5 pb-1 pt-3 text-caption font-medium text-sidebar-muted first:pt-1">
                      {group.label}
                    </h3>
                    {group.items.map((conversation) => {
                      const href = `/app/c/${conversation.id}`;
                      const pinTarget: PinItem = {
                        type: "conversation",
                        id: conversation.id,
                      };
                      return (
                        <ConversationRow
                          key={conversation.id}
                          href={href}
                          title={titleOf(conversation)}
                          active={pathname === href}
                          onClick={onClose}
                          menuOpen={menuFor === conversation.id}
                          onMenuOpenChange={(next) =>
                            setMenuFor(next ? conversation.id : null)
                          }
                          actions={[
                            {
                              icon: isPinned(pinItems, pinTarget)
                                ? ICONS.unpin
                                : ICONS.pinned,
                              label: isPinned(pinItems, pinTarget)
                                ? "Unpin"
                                : "Pin",
                              onClick: () => {
                                void togglePin.mutateAsync(pinTarget);
                              },
                            },
                            {
                              icon: ICONS.rename,
                              label: "Rename",
                              onClick: () => {
                                setRenameTarget(conversation);
                                setRenameValue(titleOf(conversation));
                              },
                            },
                            {
                              icon: ICONS.moveToMatter,
                              label: "Move to matter",
                              onClick: () => {
                                setMoveTarget(conversation);
                                setMoveMatterId(matters.data?.[0]?.id ?? "");
                              },
                            },
                            {
                              icon: ICONS.delete,
                              label: "Delete",
                              danger: true,
                              onClick: () => {
                                setArchiveTarget(conversation);
                              },
                            },
                          ]}
                        />
                      );
                    })}
                  </div>
                ))}

                {canToggleHistory ? (
                  <button
                    type="button"
                    className={navRowClass(false, false)}
                    onClick={() => setExpanded(!historyExpanded)}
                  >
                    {historyExpanded ? (
                      <ChevronUp
                        className={ICON_SIZES.inline}
                        strokeWidth={ICON_STROKE}
                        aria-hidden="true"
                      />
                    ) : (
                      <ChevronDown
                        className={ICON_SIZES.inline}
                        strokeWidth={ICON_STROKE}
                        aria-hidden="true"
                      />
                    )}
                    {historyExpanded ? "Show less" : "Show more"}
                  </button>
                ) : null}

                {historyExpanded && conversations.isFetchingNextPage ? (
                  <ConversationListSkeleton />
                ) : null}
              </div>
            )}
          </nav>
        </SidebarSection>

        {/* Collapsed rail: the chat list (the flex-1 child) is hidden, so this
            keeps the profile pinned to the bottom in both states. */}
        {rail ? (
          <div className="hidden min-h-0 flex-1 md:block" aria-hidden="true" />
        ) : null}

        <div
          className={cn(
            "shrink-0 border-t border-sidebar-border p-2",
            rail && "md:px-1",
          )}
        >
          <ProfileMenu
            user={user}
            loading={userLoading}
            compact={rail}
            capabilities={defaultCapabilities()}
          />
        </div>
      </aside>

      {railTooltip.tooltip}

      <ConfirmDialog
        open={Boolean(archiveTarget)}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) setArchiveTarget(null);
        }}
        title="Delete this conversation?"
        description={deleteChatDescription(
          capabilities.data?.conversation_purge_days,
        )}
        confirmLabel="Delete"
        loading={archiveConversation.isPending}
        onConfirm={archiveSelected}
      />

      <FormDialog
        open={Boolean(renameTarget)}
        onOpenChange={(next) => {
          if (!next) setRenameTarget(null);
        }}
        title="Rename chat"
      >
        {renameTarget ? (
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              const next = renameValue.trim();
              if (next) {
                void setTitle
                  .mutateAsync({ id: renameTarget.id, title: next })
                  .then(() => {
                    toast.success("Chat renamed.");
                    setRenameTarget(null);
                  })
                  .catch((error: unknown) =>
                    toast.error(
                      error instanceof Error
                        ? error.message
                        : "Could not rename.",
                    ),
                  );
              }
            }}
          >
            <Input
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
              aria-label="Conversation title"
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
              <Button type="submit">Save</Button>
            </div>
          </form>
        ) : null}
      </FormDialog>

      <FormDialog
        open={Boolean(moveTarget)}
        onOpenChange={(next) => {
          if (!next) setMoveTarget(null);
        }}
        title="Move to matter"
      >
        {!moveTarget ? null : (matters.data ?? []).length === 0 ? (
          <p className="mt-3 text-body text-muted-foreground">
            Create a matter first.
          </p>
        ) : (
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!moveMatterId) return;
              void attachToMatter
                .mutateAsync({
                  matterId: moveMatterId,
                  conversationId: moveTarget.id,
                })
                .then(() => {
                  toast.success("Moved to matter.");
                  setMoveTarget(null);
                })
                .catch((error: unknown) =>
                  toast.error(
                    error instanceof Error ? error.message : "Could not move.",
                  ),
                );
            }}
          >
            <Select
              className="w-full"
              value={moveMatterId}
              onChange={(event) => setMoveMatterId(event.target.value)}
              aria-label="Matter"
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
                onClick={() => setMoveTarget(null)}
              >
                Cancel
              </Button>
              <Button type="submit">Move</Button>
            </div>
          </form>
        )}
      </FormDialog>
    </>
  );
}
