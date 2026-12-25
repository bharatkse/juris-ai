# Design-parity review (claude.ai structure, Juris-AI brand)

| Screen | Deviation | Fix | Status |
|---|---|---|---|
| Sidebar | Settings, Memory, Theme lived in the rail | Work nav only; profile menu at bottom | Fixed |
| Sidebar sections | Recents only | Pinned → Matters → Chats and tasks; Library as a work link | Fixed |
| Conversation row | Archive icon only | `…` menu: pin, rename, delete, move to matter | Fixed |
| Profile menu | `details/summary`, no keyboard trap | Popover, arrows, Esc, `aria-haspopup`, role gating | Fixed |
| Settings | Single scrolling page `/app/settings` | `/settings/*` two-column nav, `max-w-3xl` rows | Fixed |
| Settings on mobile | Same desktop cards | Top selector + content | Fixed |
| Memory | Flat card list | Master-detail + `/settings/memory/[id]` | Fixed |
| Matters | Missing | `/matters`, `/matters/[id]` | Fixed |
| Pinned | Missing | Sidebar section, reorder + keyboard Up/Down | Fixed |
| Search | Inline recents filter | ⌘K palette (chats, matters, actions) | Fixed |
| Shortcuts | Missing | `?` overlay | Fixed |
| Chat empty | Greeting already serif + starters | Unchanged (Juris-AI copy) | OK |
| Composer | `rounded-xl`, circular send | Unchanged | OK |
| Light theme | Pure white canvas | Tokens already `#FFFFFF` | OK |
| Toasts | top-right, surface token | Unchanged | OK |
| Share | No API | Hidden | OK |
| Library | Hidden behind flags | `/library` sidebar entry + honest empty/local UI | Fixed |
| Sidebar toggle | Mouse only; collapsed rail flashed expanded on load | ⌘/Ctrl+B (ignored under a dialog); pre-paint rail from `sidebar-script.tsx` | Fixed |
| Chat history groups | Today and Older unlabeled | Labelled groups: Today, Yesterday, Previous 7 days, Older (newest first inside each) | Fixed |
| Mobile drawer | Closed drawer reachable by Tab; focus not moved | `inert` while closed; focus in on open, back to the opener on close | Fixed |
| Rename / Move dialogs | Non-modal `<dialog open>` | `FormDialog` (`showModal`, Esc, labelled) | Fixed |
| Conversation header menu | Hand-rolled, no keyboard | `RowMenu` toolbar variant: arrows, Home/End, Esc, outside click | Fixed |
| Failed / cancelled turn | Rendered as an empty answer | "This answer failed" + Retry (latest only), "Stopped", still-working placeholder | Fixed |
| Composer while streaming | Input disabled | Editable; send stays blocked until the turn ends | Fixed |
| Citations | Chips under the answer | Unchanged; inline markers wait on K14 | OK |
| Collapsed rail | Profile jumped up (no flex filler); rail scrolled sideways (clipped `left-full` tooltips/flyout); 16px toggle icon | Filler keeps the profile at the bottom in both states; tooltips render in a portal (`rail-tooltip.tsx`); all rail icons 18px | Fixed |
| Rail "Pinned" | Hover flyout clipped by the sidebar, never visible | Clicking expands the sidebar to the Pinned section | Fixed |
| Sidebar expand control | Two expand buttons (rail + header) when collapsed | Rail button only | Fixed |
| Truncated titles | Ellipsis without the full name | `title` on chat and matter rows | Fixed |
| Profile menu | Upward only; off screen from the mobile header; clipped in the rail | Portal menu: up (sidebar), right (rail), down (mobile header, avatar-only) | Fixed |
| Modals | Each dialog hand-rolled: palette and shortcuts were divs with no focus trap or title; New matter had no Esc; tall forms ran off short screens | One `Modal` shell (`components/ui/modal.tsx`, native `showModal`): focus trap, inert page, Esc, `aria-labelledby` title, `max-h-[calc(100dvh-2rem)]` with internal scroll, full-height sheet under `sm` | Fixed |
| New matter / Library Rename, Add to matter | Separate dialog markup per screen | All on `FormDialog` (wraps `Modal`) | Fixed |
| Search palette / Shortcuts | Backdrop button + div, own Esc handler | `Modal` (palette top-aligned, visually hidden title) | Fixed |
| Citations panel | `aria-label` only | Non-modal panel labelled by its heading (`aria-labelledby`) | Fixed |
| Answer markdown | Whole answer scrolled sideways (`overflow-x-auto`); long inline code widened it | Inline code wraps (`break-words`, `overflow-wrap:anywhere`); only `pre` and tables scroll | Fixed |
| Code block | Copy button sat over the first line of long code | Button in its own right gutter outside the scrolling `pre` | Fixed |
| Conversation loading | Skeleton composer floated mid-page and was shorter than the real one | Skeleton fills the height chain; composer card + disclaimer match the real one (no jump on load) | Fixed |
| Library layout toggle | Selected = outline button, other = ghost; misaligned with Sort | One segmented control (`aria-pressed`), 40px high like the Sort select | Fixed |
| Library gallery | Auto-fill grid, search beside the sort, no type filter or paging, date only | Search and Upload in the header; type chips from the real file types; 1/2/3/4 columns; cards lift on hover, "Added X ago", Download in the menu; skeleton cards; "Show more" by 24 | Fixed |
| Matters layout | One-column list; detail page one long column | Searchable, sortable card grid (Recent activity, Name, Created); detail has chats + composer on the left and a collapsible details panel (a drawer below `lg`) | Fixed |
| Chat layout | Boxed progress card; history without date headings; Copy only; composer max 192px, at the bottom of an empty chat | One scroll area (the message list); subtle stream status line; Today / Yesterday / Previous 7 days / Older; Copy, Retry and Good/Bad (device-local) under answers; composer up to 40% of the viewport with an answer-model picker; empty chat centres greeting, composer and 4 chips | Fixed |
| Type scale | Raw Tailwind sizes (`text-2xl` titles 24px, `text-lg`/`text-xl` dialog and markdown headings, `text-[11px]`, `text-[17px]`) off the token scale | Tailwind `fontSize` is generated from `docs/design/tokens.json` and replaces the default scale: `text-display`, `text-h1` (22), `text-h2` (16), `text-body` (14/22), `text-body-serif`, `text-caption`, `text-label` (12, 0.04em, uppercase) | Fixed |
| Hero sizes | No tokens for the landing, auth and empty-chat headlines | Added to `tokens.json`, current sizes kept: `text-hero` 60 (landing from sm), `text-hero-sm` 36 (landing under sm, empty chat from sm), `text-display-lg` 30 (auth panel, empty chat under sm), `text-lead` 18 (landing lead) | Fixed |
| Headings | Settings sections all `h1` (Profile had three); conversation page had none | One `h1` per page: `PageHeader` or `SettingsSection level={1}` for the page title, `h2` for other sections; on `/app/c/{id}` the conversation header's title is the `h1`. Each name is shown once, from `config/pages.ts` (JA-133) | Fixed |
| Icons | Mixed sizes (12–20px) and missing strokes (theme toggle, landing, forms) | `ICON_SIZES` roles: nav 18, inline/menu 16, chip 14, empty-state 20; `ICON_STROKE` on every icon. Logo mark unchanged | Fixed |
| Guard | Nothing stopped off-scale sizes | ESLint `no-restricted-syntax` (`src/**`): raw `text-xs…9xl` / `text-[Npx]`, a `strokeWidth` other than `ICON_STROKE`, a lucide icon without one, a raw `size-*` on an icon | Fixed |
| Settings "Back to chat" | Always `/app` | Last workspace route of this tab (`sessionStorage`, pathname only, default `/app`, storage errors fall back) | Fixed |
| Settings nav | No Help; Admin only in the profile menu; mobile select showed the first item on routes not in the list | Help always; Admin and Permissions behind the profile-menu gates, highlighted on their routes; select shows "Choose a section" when nothing matches | Fixed |
| `/app/approvals` | Heading "Plans" (shell title "Approvals") | Heading "Approvals" | Fixed |
| Sign in | "Welcome back." toast on every login | No toast: the redirect is the feedback | Fixed |
| Chambers (was Dashboard) | Missing | `/chambers` sidebar item (`/dashboard` redirects) (nav icon, active state, rail tooltip): recent conversations (`GET /conversations`, newest `updated_at` first), device-local matters (an info icon explains they are stored in this browser), 7-day activity from conversation `updated_at` only; loading, empty and error states per section; no usage numbers. `/app` stays the post-login landing | Fixed |
| Appearance settings | Theme switch lived in General | `/settings/appearance` holds the existing light/dark switch (no new options); General keeps language and time zone. The switch renders its stored state after mount (it showed "off" in dark before) | Fixed |
| Sign up | "Your workspace is ready." toast | No toast: the redirect is the feedback | Fixed |
| Accessibility (axe) | Logo SVG unnamed; icon-only matter delete button and profile photo/email inputs unlabelled; library card `aria-label` hid its text; profile trigger's `aria-label` didn't match its visible text; code blocks not keyboard-scrollable | Logo is `role="img"` "Juris AI"; "Delete matter", "Upload profile photo" and "Email" labels; card named by its content; profile trigger named by its content (initials `aria-hidden`, name and email kept as `sr-only` when collapsed); `pre` is focusable. 0 serious/critical on every route | Fixed |
| Inline code size | `text-[0.85em]` (off the token scale) | `text-body` | Fixed |
| Layout suite | Layout checked by hand per commit | `tests/layout/` (`make web-layout-test`, `make web-check`): overflow, pinned profile, token sizes, dialogs, nav and deep links, no auth toasts, one h1, axe, screenshot baselines; unmocked `/api` calls fail the test (e2e too) | Fixed |
| First message | Send on `/app` created the conversation and only pre-filled the new page's composer: the question needed a second Send | A typed question (and its files) is handed to the new conversation in memory and sent once the page loads; nothing goes in the URL, so a reload never resends. Starter prompts still pre-fill | Fixed |
| Memory list and detail | The API's single `content` showed as title and again as preview; editing prepended the title again on every save | First line is the title, the rest the body (a one-line memory is title only); the preview and body render only when there is a body; edits round-trip unchanged; a title alone can be saved | Fixed |
