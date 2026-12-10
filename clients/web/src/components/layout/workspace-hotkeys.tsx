"use client";

import { useEffect, useState } from "react";

import { CommandPalette } from "@/components/layout/command-palette";
import { ShortcutsDialog } from "@/components/layout/shortcuts-dialog";
import { SIDEBAR_TOGGLE_EVENT } from "@/config/sidebar";

function typingInField(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    target.isContentEditable
  );
}

export const OPEN_SEARCH_EVENT = "juris:open-search";

/** True while any modal surface is open: ⌘/Ctrl+B must not move the shell under it. */
export function dialogOpen(root: ParentNode = document): boolean {
  return Boolean(
    root.querySelector('dialog[open], [role="dialog"], [aria-modal="true"]'),
  );
}

export function openWorkspaceSearch(): void {
  window.dispatchEvent(new Event(OPEN_SEARCH_EVENT));
}

export function WorkspaceHotkeys() {
  const [searchOpen, setSearchOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);

  useEffect(() => {
    function openSearch() {
      setShortcutsOpen(false);
      setSearchOpen(true);
    }
    window.addEventListener(OPEN_SEARCH_EVENT, openSearch);
    return () => window.removeEventListener(OPEN_SEARCH_EVENT, openSearch);
  }, []);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const meta = event.metaKey || event.ctrlKey;
      if (meta && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setShortcutsOpen(false);
        setSearchOpen((open) => !open);
        return;
      }
      if (
        meta &&
        !event.altKey &&
        !event.shiftKey &&
        event.key.toLowerCase() === "b"
      ) {
        event.preventDefault();
        if (!dialogOpen())
          window.dispatchEvent(new Event(SIDEBAR_TOGGLE_EVENT));
        return;
      }
      if (event.key === "?" && !meta && !typingInField(event.target)) {
        event.preventDefault();
        setSearchOpen(false);
        setShortcutsOpen((open) => !open);
      }
      if (event.key === "Escape") {
        setSearchOpen(false);
        setShortcutsOpen(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <>
      <CommandPalette open={searchOpen} onClose={() => setSearchOpen(false)} />
      <ShortcutsDialog
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
    </>
  );
}
