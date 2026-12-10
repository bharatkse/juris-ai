"use client";

import { Modal } from "@/components/ui/modal";

const SHORTCUTS = [
  { keys: "⌘ K", action: "Search chats and projects" },
  { keys: "⌘ B", action: "Show or hide the sidebar" },
  { keys: "?", action: "Keyboard shortcuts" },
  { keys: "Enter", action: "Send message" },
  { keys: "Shift + Enter", action: "New line in composer" },
  { keys: "Esc", action: "Close dialog or menu" },
] as const;

export function ShortcutsDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title="Keyboard shortcuts"
      className="w-[min(92vw,28rem)]"
    >
      <ul className="mt-4 space-y-2">
        {SHORTCUTS.map((item) => (
          <li
            key={item.keys}
            className="flex items-center justify-between gap-4 text-body"
          >
            <span>{item.action}</span>
            <kbd className="rounded-md border border-border bg-hover px-2 py-0.5 text-caption">
              {item.keys}
            </kbd>
          </li>
        ))}
      </ul>
    </Modal>
  );
}
