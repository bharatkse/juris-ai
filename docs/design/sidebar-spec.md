# Sidebar structure

The workspace sidebar follows this order:

1. Header with the Juris-AI wordmark and collapse toggle.
2. Plain primary navigation rows: New chat, Search, Library, and Projects. Each is a `NavItem` of the same height. New chat navigates to the empty `/app` draft and does **not** create a conversation. Projects navigates to `/projects` (and stays active on `/projects/{id}`) and does not create a conversation. Creation happens only on the first message (or a ⌘K New chat that lands on the same draft), then the URL is replaced with `/app/c/{id}`.
3. Collapsible Pinned section, always visible. Empty state: “Pin chats and projects from the … menu”. Pinned conversations leave the Chats and tasks list so they are not duplicated. Pinned projects stay in this section only.
4. There is no Projects section, recent-project list, “View all” row, or sidebar `+`. New project lives on the `/projects` page.
5. Chats and tasks history is the only scrolling region. The header, primary rows, and Pinned stay fixed; the profile block stays pinned to the bottom. The list uses a thin token scrollbar with `scrollbar-gutter: stable`, shown while hovering or scrolling. The first `SIDEBAR_HISTORY_PREVIEW_COUNT` (8) items render first. **Show more** reveals the rest; **Show less** collapses it. Recency groups keep Yesterday and Previous 7 days headers. Today and anything older than the previous-7-days bucket render without a header, with a small gap before the older items. Each conversation row has a `MessageSquare` icon in a 20px slot. Empty drafts are not listed.
6. Profile block pinned to the bottom.

`SidebarSection` owns shared section headers, keyboard disclosure, reduced-motion-aware transitions, and namespaced local storage persistence. Primary links share `NavItem` styling. Library lives at `/library` (`/app/documents` and `/documents` redirect there). Row overflow menus (`RowMenu`) render in a portal to the right of the “…” button (`sideOffset` 6px, collision padding 8px) so the sidebar `overflow` cannot clip them. On a narrow viewport where neither side fits, the menu becomes a bottom sheet.
