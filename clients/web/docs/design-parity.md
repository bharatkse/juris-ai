# Design-parity review (claude.ai structure, Juris-AI brand)

| Screen | Deviation | Fix | Status |
|---|---|---|---|
| Sidebar | Settings, Memory, Theme lived in the rail | Work nav only; profile menu at bottom | Fixed |
| Sidebar sections | Recents only | Pinned → Projects → Chats and tasks; Library as a work link | Fixed |
| Conversation row | Archive icon only | `…` menu: pin, rename, delete, move to project | Fixed |
| Profile menu | `details/summary`, no keyboard trap | Popover, arrows, Esc, `aria-haspopup`, role gating | Fixed |
| Settings | Single scrolling page `/app/settings` | `/settings/*` two-column nav, `max-w-3xl` rows | Fixed |
| Settings on mobile | Same desktop cards | Top selector + content | Fixed |
| Memory | Flat card list | Master-detail + `/settings/memory/[id]` | Fixed |
| Projects | Missing | `/projects`, `/projects/[id]` | Fixed |
| Pinned | Missing | Sidebar section, reorder + keyboard Up/Down | Fixed |
| Search | Inline recents filter | ⌘K palette (chats, projects, actions) | Fixed |
| Shortcuts | Missing | `?` overlay | Fixed |
| Chat empty | Greeting already serif + starters | Unchanged (Juris-AI copy) | OK |
| Composer | `rounded-xl`, circular send | Unchanged | OK |
| Light theme | Pure white canvas | Tokens already `#FFFFFF` | OK |
| Toasts | top-right, surface token | Unchanged | OK |
| Share | No API | Hidden | OK |
| Library | Hidden behind flags | `/library` sidebar entry + honest empty/local UI | Fixed |
| Sidebar toggle | Mouse only; collapsed rail flashed expanded on load | ⌘/Ctrl+B (ignored under a dialog); pre-paint rail from `sidebar-script.tsx` | Fixed |
| Chat history groups | Today and Older unlabeled | Today, Yesterday, Previous 7 days, Older | Fixed |
| Mobile drawer | Closed drawer reachable by Tab; focus not moved | `inert` while closed; focus in on open, back to the opener on close | Fixed |
| Rename / Move dialogs | Non-modal `<dialog open>` | `FormDialog` (`showModal`, Esc, labelled) | Fixed |
| Conversation header menu | Hand-rolled, no keyboard | `RowMenu` toolbar variant: arrows, Home/End, Esc, outside click | Fixed |
| Failed / cancelled turn | Rendered as an empty answer | "This answer failed" + Retry (latest only), "Stopped", still-working placeholder | Fixed |
| Composer while streaming | Input disabled | Editable; send stays blocked until the turn ends | Fixed |
| Citations | Chips under the answer | Unchanged; inline markers wait on K14 | OK |
