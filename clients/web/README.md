# Juris AI Web

Next.js 15 App Router (TypeScript, npm) for marketing, authentication,
conversations, streaming chat, attachments, citations, HITL approvals, usage
limits, and profile settings.

## Requirements

- Node.js 20.9 or newer (below 23)
- FastAPI on `http://localhost:8001` by default (`/api/v1`)

## Setup

```bash
# from repo root
make web-install
make web-dev
```

Or:

```bash
cd clients/web
cp .env.example .env.local
npm ci
npm run dev
```

Open [http://127.0.0.1:3100](http://127.0.0.1:3100). Port 3100 avoids Grafana on 3000.

## Environment

| Variable                                  | Where                | Default                        | Notes                                                                                |
| ----------------------------------------- | -------------------- | ------------------------------ | ------------------------------------------------------------------------------------ |
| `BACKEND_API_URL`                         | server only          | `http://127.0.0.1:8001/api/v1` | FastAPI base. Never prefix with `NEXT_PUBLIC_`. In Docker: `http://api:8000/api/v1`. |
| `AUTH_COOKIE_INSECURE_DEV`                | server only          | `false`                        | `true` drops `Secure` from the session cookies, for Safari on plain-http localhost. Refused (the BFF throws) when `NODE_ENV=production`. |
| `NEXT_PUBLIC_CHAT_STREAMING`              | browser              | `true`                         | Set `false` to use synchronous `POST /chat`.                                         |
| `NEXT_PUBLIC_FEATURE_CONVERSATION_RENAME` | browser              | `false`                        | Unused for titles; titles use the titles backend below.                              |
| `NEXT_PUBLIC_FEATURE_*_BACKEND`           | browser (build-time) | see below                      | `http` or `local` adapter for that feature.                                          |
| `NEXT_PUBLIC_FEATURE_ADMIN`               | browser              | `false`                        | Show Admin in the profile menu.                                                      |
| `NEXT_PUBLIC_FEATURE_PERMISSIONS`         | browser              | `false`                        | Show Permissions in settings and the profile menu.                                   |
| `PLAYWRIGHT_BASE_URL`                     | tests                | `http://127.0.0.1:3100`        | Optional.                                                                            |
| `PLAYWRIGHT_DESIGN_BASE_URL`              | design capture       | `http://127.0.0.1:3107`        | Dedicated Next port for reference PNGs.                                              |
| `WEB_PORT`                                | Compose              | `3100`                         | Host port mapping.                                                                   |
| `NEXT_PUBLIC_DEFAULT_THEME`               | browser (build-time) | `light`                        | `light` or `dark` only. Inlined by Next; pass as a Docker **build arg**.             |

Copy `.env.example` to `.env.local` for local Next.js. Access/refresh tokens stay in `httpOnly` cookies; browser JS never sees them.

Session cookies are `httpOnly`, `Secure` and `SameSite=Lax` in every
environment. Chromium and Firefox accept `Secure` cookies on
`http://localhost` and `http://127.0.0.1`; Safari doesn't, so sign-in there
loops back to the login page. For Safari on plain-http localhost, set
`AUTH_COOKIE_INSECURE_DEV=true` in `.env.local` (dev server only; never in
production, where the BFF refuses it).

The refresh token rotates on every use. The BFF shares one refresh between
parallel requests that got a `401` (per server process), and logout sends
the refresh token to `POST /auth/logout` so the backend revokes it.

## Scripts

```bash
npm run dev             # Next.js on :3100
npm run lint            # ESLint, max-warnings=0
npm run format          # Prettier
npm run typecheck       # tsc --noEmit
npm test                # Vitest (`tests/config/vitest.config.ts`)
npm run build           # production bundle (standalone)
npm run e2e             # Playwright (`tests/e2e/playwright.config.ts`)
npm run design:capture  # visual refs (`tests/design/playwright.config.ts`)
```

From the repo root: `make web-ci` (OpenAPI drift check + lint + typecheck + test + build).
API types come from the backend: `make openapi-dump` writes `openapi/openapi.json`
from the FastAPI app, `make web-api-types` generates `src/types/openapi.d.ts` from it,
and `src/types/api.ts` aliases those schemas. `make web-ci` fails if either file is
out of date. Don't edit them by hand.
`make web-e2e` and `make web-design-capture` run Playwright from the moved configs.

Both Playwright suites import `test` from `tests/support/api-guard.ts`: any
`/api/**` call a spec doesn't mock gets a 500 and fails the test, so no spec
reaches a live backend.

### Layout suite (`tests/layout/`)

Every route (the 29 in `navigation.ts` plus `/chambers` and
`/settings/appearance`) at 1440, 1024 and 390, light and dark, against a
production build served by `next start` on port 3140 (built into
`.next-layout`, so a dev server or another build can't swap the chunks
mid-run). It checks:

- no horizontal overflow (document and sidebar);
- the profile stays pinned to the bottom of the sidebar;
- font sizes, icon sizes and stroke widths come from the tokens;
- each dialog fits the viewport, is labelled, and closes on Esc;
- nav links and deep links load;
- no toast or dialog appears after login or register;
- each route has exactly one h1;
- axe finds no serious or critical issues;
- screenshot baselines match (`__screenshots__/`: 1440 and 390 in light,
  plus dark for app, chat, library, chambers and settings).

```bash
make web-layout-test    # the suite, inside mcr.microsoft.com/playwright at the locked version
make web-layout-update  # regenerate the baselines; review the PNG diff before committing
make web-check          # lint + typecheck + unit tests + build + web-layout-test
```

Screenshots only match inside that image (fonts and rendering vary by host).
Run on the host, `npx playwright test --config tests/layout/playwright.config.ts`
skips them and runs everything else.

### README screenshots (`tests/readme/`)

`make readme-screenshots` regenerates the images in the root README
(`docs/images/readme/`): the same build, image and mocked backend as the
layout suite (`fixtures.ts` takes a `dataset` option), with the fictional data
in `tests/readme/data.ts` (no real people, clients or case numbers). Then
`tests/readme/optimise.mjs` writes palette PNGs and fails on any file of
300 KB or more. Re-run it after a UI change that the README shows.

## API integration

The browser never talks to FastAPI hosts or ports. It calls same-origin `/api/auth/*` and `/api/backend/*`. `src/lib/api/client.ts` unwraps `ApiResponse`, times out, retries **GET/HEAD** on network/502/503/504, and normalizes `ApiError`. Feature modules live in `src/features/<name>/api.ts` with TanStack Query hooks.

There is no `GET /auth/me`. `/api/auth/me` decodes JWT `sub` and loads `GET /users/{id}`. Messages are `GET /conversations/{id}/messages` (not `/events`).

**Usage limits** (`src/features/usage/`). `/settings/usage` shows the daily and weekly meters (`GET /me/usage`: used, limit or unlimited, reset time) and today's questions. Admins (`can_manage_settings`) also get the limits editor (`GET`/`PUT /admin/settings/quota`: limits per role, where `member` must stay, and per-user limits; an empty field is no limit; both lists go back with their versions, and a 409 asks for a reload) and usage by user (`GET /admin/usage/users`), where each row of the current window has "Reset usage" (confirm first; `POST /admin/usage/users/{user_id}/reset?quota_window=` the window shown; it zeroes that window only and keeps the history). After a reset every usage query refetches, so the admin's own locked composer unlocks at once and another user's on its next refetch. An unlimited window still shows the tokens used, "Unlimited" and the reset time. The composer reads the same meters (`useComposerUsage`): from 80% of a window it shows a warning, and on a used-up window it locks Send (the draft stays editable). While locked it refetches every 60 s, on window focus and at `resets_at`, so a limit an admin raises (or a new override) unlocks without waiting for the reset; the server decides, and the client clock only drives the reset text. A turn's `usage_warning` (`POST /chat`, the stream's `complete` event, and the approval decision or resume that ran the paused turn) is merged into the cached meters at once (`used` = the higher of the two), with a refetch 2 s later once the server's counters settle; a 429 `USAGE_LIMIT_REACHED` merges its `details` (`ApiError.usageLimit`) so the lock engages without waiting, and the chat error banner then stays hidden. Reset times are shown in the viewer's time zone.

**Models** (`src/features/models/`). Providers and models are data: every name, hint, effort, price and role comes from the settings API, so a new one needs no change here (`tests/unit/test_no_provider_literals.py` in the backend checks that this source names none). `/settings/models` is listed for whoever may manage settings (`can_manage_settings`: admins) and, for other users, only while `GET /capabilities` says they may pick their own models (`llm_user_overrides`). One column, each role (Planning model, Answer model) a row of two selects (`RoleRow`): side by side on a wide screen, stacked at 390 px. "My models" (`GET /me/settings/llm`): a provider select (Default, then each provider; one without a usable key disabled with "(no key)") and, unless Default, a model select with that provider's ready models, newest first, the newest tagged "Latest". A provider change resets the model select and saves nothing; a model, or Default, saves at once (`PUT /me/settings/llm/roles/{role}`, `null` for Default) with a toast, and a failed save goes back to what was saved. Under it: "Default: Grok (xAI) · grok-4.7 (latest)", and when the first choice can't be used "Using Local · qwen3:8b: …" with the reason (`fallback_reason`); a saved pick that isn't ready any more stays selected as "(unavailable)"; a local model shows "Can be slow without a GPU." While users can't pick (`overrides_enabled` false) the section says "Your administrator chooses the models." and names the defaults. Managers also get "Default for everyone" (`GET`/`PUT /settings/llm/defaults/{role}`): the same two selects, no Default, the model select starting with "Latest (auto)" (not for local), saved on a model change; and "API keys" (`GET /settings/llm/providers`): one row per hosted provider (`KeyRow`) with the key's last 4 ("••••a1b2"), "No key" or "Key invalid · Re-enter key", Add key / Replace / Re-enter, Remove, "Refresh models", "N models · synced 5 minutes ago" (`ready_count`), a failed sync in red, and "+N unavailable" (`unavailable`), a disclosure listing each with why and "Re-check". Models come from the provider: there is nothing to type in. While a model is being checked the providers poll every 5 s.

**Provider keys never travel or rest in the clear in the browser.** The key field is an uncontrolled password input. On submit the key is read from the DOM once, the field is cleared, and `encryptCredential()` (`src/features/models/encrypt-credential.ts`) encrypts `{provider, api_key, iat}` (Unix seconds) to the server's transport key (`GET /settings/llm/key-encryption`: ECIES on P-256, AES-256-GCM, Web Crypto). Only then is a mutation called, with `{kid, epk_jwk, iv, ciphertext}`: the key is never in React state, the query cache, a request body, storage or a log. Responses carry only the last 4 characters. Web Crypto needs a secure context: HTTPS, or `localhost`/`127.0.0.1` in development.

Copy lives in `src/constants/copy.ts`. UI copy never names the implementation: `src/constants/ui-copy.test.ts` fails on "endpoint", "API" (except "API keys"), "FastAPI", "NEXT_PUBLIC_", "route", "POST /" or "GET /" in JSX text or any prose string in `src/` (`console.*` arguments excepted). Chat stream protocol errors show `COPY.answerFailed` and log the detail with `console.error`. Every other chat error (the error banner, failed turns, approval decisions) shows copy chosen by error code from `src/features/chat/error-copy.ts`, with a generic fallback for unknown codes; the server's message, which can name hosts, URLs or settings, goes only to `console.error` (`logChatError`).

**Integrations** (`src/features/integrations/`, `src/app/api/connections/[integration]/`). Settings → Integrations shows a row for every integration the API lists and `catalog.ts` has texts for, today Gmail, with the connected address, and connects or disconnects it. `POST /api/connections/<integration>/start` returns the vendor's address to the page and puts the API's `flow` into its own cookie: `HttpOnly`, `Secure`, `SameSite=None`, 10 minutes, and sent to `/api/connections/<integration>/callback` only. Google posts its answer there from its own site, so that request has no session: the cookie says who it is for. The route passes the code on, keeps and logs nothing, and answers 303 to `/settings/integrations?integration=<integration>&result=<result>`. The general proxy refuses both API routes, so a page never gets the `flow`. The callback address must be registered with the vendor exactly as the browser uses it.

**Approval cards** (`src/features/approvals/`). A waiting card loads the message itself (`useApprovalDraft`, `GET /approvals/{id}/draft`) and shows every field, one it doesn't know included. Approve and Edit stay off until it is there; after an error only Reject and "Load again" work. The decision carries the message's fingerprint, so the server refuses one for a message that wasn't shown, and the card then loads the current one. The message is plain text only: `visible-text.ts` marks characters that don't show (`[U+202E]`) and warns about addresses with look-alike letters or an `xn--` domain. It is never stored in the browser and is dropped with the card (`gcTime: 0`). Edit is a form, and only changed fields are sent. `logic.ts` picks the text from `send_outcome`, and for a message that was not sent from `not_sent_reason`; with a `retry_at`, Retry appears once that time has come. For an email from the user's own Gmail the card shows the sender and has a second step, `google-question.tsx`: our message and Google's question, both as plain text, with "Allow once" and "Don't allow". Nothing answers by itself. "Review again" (`can_renew`) puts a new approval on the same card, and "Check again" after `unknown` only asks how the send ended. A failed retry says so on the card. When no answer came back (network error, timeout, 502, 503, 504) the card says the connection was lost, not that sending failed, because the message may have gone out; the stored state then decides. The browser and the proxy wait 10 minutes for chat and approval requests (`AGENT_REQUEST_TIMEOUT_MS` in `src/lib/api/timeouts.ts`), since a decision also runs the send and the answer after it.

**General-information answers.** An answer the library didn't cover carries `answer_basis: "general_knowledge"` (on the message, and in the stream `complete` event's `response_metadata`); its text has no label. The answer shows a warning-tone `Badge` "General information" above it with an `InfoTip` (a "document search isn't enabled" variant when RAG is off). Messages stored before the change start with the old sentence ("Not found in the indexed library; …" or "Document search isn't enabled in this deployment; …"): `presentAnswer()` (`src/features/chat/answer-basis.ts`) strips it from the start and shows the badge instead. Copy takes the stripped text, never the badge.

**Incomplete answers.** `turnStatusCopy()` (`src/features/chat/turn-status.ts`) adds a note under an answer the server marked: "This answer is incomplete" (`status` or `completeness` `incomplete`; the turn can be retried) or "This answer may not list every item" (`completeness` `list_may_be_short`, `status` `complete`).

## Navigation and icons

Work, settings, and profile menus are typed in `src/config/navigation.ts`. Rows render through `NavItem` (sidebar / settings) and `MenuItem` (popovers). Icons are Lucide only (`strokeWidth` 1.75). Sidebar rows are `h-9` (`h-10` on mobile), `px-2.5`, `gap-2.5`, with a 20px icon slot so labels share an x-offset. Expanded sidebar is `w-sidebar` (260px); collapsed rail is `w-sidebar-rail` (56px).

## Route map

| Path                                                                                                                            | Shell             |
| ------------------------------------------------------------------------------------------------------------------------------- | ----------------- |
| `/app`, `/app/c/{id}`                                                                                                           | Chat sidebar      |
| `/library` (`/app/documents`, `/documents` redirect)                                                                            | Chat sidebar      |
| `/app/approvals`                                                                                                                | Chat sidebar      |
| `/matters`, `/matters/{id}`                                                                                                   | Chat sidebar      |
| `/chambers`                                                                                                                     | Chat sidebar      |
| `/settings/{profile,general,appearance,memory,privacy,usage,models,system,help,admin}` | Settings nav only |
| `/settings/memory/{id}`                                                                                                         | Memory detail     |

`/app/settings` and `/app/memory` redirect to `/settings/profile` and `/settings/memory`.

Notifications, Permissions and API keys are hidden until they have a backend: `HIDDEN_SETTINGS_PAGE_IDS` in `src/config/hidden-pages.ts` keeps them out of the settings nav and profile menu, and middleware answers their paths with HTTP 404 (a page's own `notFound()` comes too late: the root `loading.tsx` has already streamed a 200). The layout suite checks the 404s. Remove an id there to bring a page back. Admin stays gated by its capability. Help shows no Documentation row until there is user help to link (`HELP_DOCUMENTATION_URL` in `placeholder-pages.tsx`).

## Feature backends

`src/config/feature-backends.ts` picks `http` or `local` per feature. Components call a repository; they never embed sample data. Local adapters live in `src/features/<feature>/adapters/local.ts`, namespace keys as `juris:{userId}:{feature}`, version the JSON envelope, and clear on sign-out.

### Backend gaps (local unless noted)

| Feature                     | Default | HTTP today                     | Contract                                                                              |
| --------------------------- | ------- | ------------------------------ | ------------------------------------------------------------------------------------- |
| Memory                      | `http`  | all (settings, list, get, add, edit, delete, clear all) | [docs/api-requests/memory.md](docs/api-requests/memory.md) |
| Matters                     | `local` | none                           | [docs/api-requests/matters.md](docs/api-requests/matters.md)                          |
| Pins                        | `local` | none                           | [docs/api-requests/pins.md](docs/api-requests/pins.md)                          |
| Library                     | `local` | none                           | [docs/api-requests/documents.md](docs/api-requests/documents.md); thumbnails and file bytes: [docs/api-requests/library-thumbnails.md](docs/api-requests/library-thumbnails.md) |
| Preferences / notifications | `local` | none                           | [docs/api-requests/preferences.md](docs/api-requests/preferences.md)            |
| Conversation titles         | `local` | no PATCH route                 | same                                                                                  |
| API keys                    | `local` | none                           | same                                                                                  |

Matters were called Projects. `/projects` and `/projects/{id}` redirect (308) to `/matters`; the local store moves `juris:{userId}:projects` to `…:matters` on first read, and pins (v2) rename type `project` to `matter`. The proposed HTTP API keeps the `projects` name (`/api/backend/projects`; the pins adapter maps the type on the wire). `NEXT_PUBLIC_FEATURE_MATTERS_BACKEND` replaces `NEXT_PUBLIC_FEATURE_PROJECTS_BACKEND`, which is still read as a fallback.

Matters (list, detail and the Chambers card) show an info icon: “Matters are stored in this browser for now and won't sync to other devices.” Library shows no storage note. The same info icon appears where a setting really is browser-only: General (preferences), the profile photo, and Memory when its backend is `local`. Proposed OpenAPI-style shapes are in [`docs/api-requests/`](docs/api-requests/). Design-parity notes: [docs/design-parity.md](docs/design-parity.md).

A hook blocks edits to `clients/web/.env.example`; copy the `NEXT_PUBLIC_FEATURE_*` table above into `.env.local` and pass the same names as Docker **build args**.

Audit vs FastAPI: [`clients/web/docs/api-audit.md`](docs/api-audit.md).

## Docker

Server stack must be up on `juris_ai_network` first.

```bash
make web-docker-build
make web-up          # production image, background
make web-logs
curl -sf http://127.0.0.1:3100/api/health
make web-down

make web-up-dev      # bind-mount + next dev
```

The image is built from [`docker/clients/web/Dockerfile`](../../docker/clients/web/Dockerfile)
with Compose context `clients/web` and `dockerfile` pointed at that file
from the context (`../../docker/clients/web/Dockerfile`). Ignore patterns
live next to the Dockerfile as `Dockerfile.dockerignore` (BuildKit), not
at the Next.js root, so the package root stays a Next app.

## Structure

```
clients/web/
├── public/
├── src/
├── tests/
│   ├── e2e/                 # Playwright e2e + playwright.config.ts
│   ├── layout/              # layout/a11y/visual suite, baselines, playwright.config.ts
│   ├── support/             # api-guard.ts: fails any unmocked /api call
│   ├── design/              # visual capture spec, PNGs, playwright.config.ts
│   └── config/              # vitest.config.ts
├── .env.example
├── .eslintrc.json .prettierrc.json .prettierignore
├── next.config.mjs next-env.d.ts postcss.config.mjs
├── tailwind.config.ts tsconfig.json
├── package.json package-lock.json
├── README.md
└── .gitignore

docker/clients/
├── docker-compose.yml
└── web/
    ├── Dockerfile
    └── Dockerfile.dockerignore

docs/                        # Client docs: API audit, API requests, design (Figma plugin, tokens)
```

Unit tests stay colocated as `src/**/*.test.ts` (Vitest `include`). There is
no dump under `tests/unit/` because moving them would split each module from
its tests.

### Why these files stay at the package root

| File                                                    | Why it stays                                                                |
| ------------------------------------------------------------------------------------------------------------------------------- | ----------------- |
| `package.json`, `package-lock.json`                     | npm / Next package root                                                     |
| `next.config.mjs`, `next-env.d.ts`                      | Next.js loads them from cwd                                                 |
| `tsconfig.json`                                         | `tsc` and Next default path                                                 |
| `postcss.config.mjs`, `tailwind.config.ts`              | PostCSS/Tailwind resolution from app root                                   |
| `.eslintrc.json`, `.prettierrc.json`, `.prettierignore` | ESLint 8 / Prettier look here; not merged into `package.json` (readability) |
| `.env.example`                                          | documents env next to `.env.local`                                          |
| `public/`, `src/`                                       | Next App Router conventions                                                 |
| `README.md`                                             | package docs                                                                |

`.next/`, `node_modules/`, and `*.tsbuildinfo` are gitignored. Incremental
TypeScript writes to `.next/cache/tsconfig.tsbuildinfo`.

- Browser calls same-origin `/api/auth/*` and `/api/backend/*` via `apiFetch` / `apiStream`.
- `app/api/backend/[...path]` attaches the Bearer token, retries once after refresh on 401, and blocks proxying `/auth/*`.
- Assistant Markdown is sanitized (`rehype-sanitize`).

## Theming

Modes: **light** and **dark** only (default **light**). `next-themes` sets `class` on `<html>` (`attribute="class"`, `enableSystem={false}`, `disableTransitionOnChange`, storage key `juris-theme`). A blocking script in `src/features/theme/theme-script.tsx` applies the stored value before paint. Stored `system` or unknown values migrate to the env default.

The light page canvas is **pure white** (`--background: 0 0% 100%` / `#FFFFFF`). Semantic tokens live in `src/config/theme.ts` and `src/styles/theme.css`. Tailwind maps them in `tailwind.config.ts` (`darkMode: "class"`). Components use `bg-background`, `bg-hover`, `bg-sidebar` — not hex or `bg-white`; ESLint (`.eslintrc.json`) fails on raw palette classes (`bg-white`, `text-gray-500`), arbitrary colours (`bg-[#fff]`) and hex/`rgb()` in `style`. Token table: [`clients/web/docs/design/runtime-tokens.md`](docs/design/runtime-tokens.md).

Shared UI (`src/components/ui/`), one of each: `Button` (variants `primary`, `secondary`, `outline`, `ghost`, `destructive`; `ghost` shows `aria-pressed` as on; sizes `sm`, `md`, `lg`, `icon`, `icon-sm`, `icon-xs`), `FileButton` (a `Button` that opens the file picker), `Select` (native, styled like `Input`), `EmptyState` (icon, title, body, action), `InfoTip` (info icon with a tooltip) and `Badge` (rounded label, tones `muted` and `warning`; not a control). Actions are `Button`s with no colour overrides; raw `<button>`s remain only for rows (nav, menu, command palette), the switch, backdrops, citation chips and the code-block copy button, which sits on the code background in both themes.

### Change the default

Set `NEXT_PUBLIC_DEFAULT_THEME=light|dark` at **build** time (`.env.local` or Compose `build.args`). Other values fail env validation. Runtime `environment:` on the container does not rewrite an already-built bundle.

Primary and accent are tokens only; do not edit components to rebrand.

## Layout

- **Shell** (`src/components/layout/app-shell.tsx`): `h-dvh`, left sidebar ~260px; below 768px a slim top bar with the sidebar button and the profile menu only (no page title).
- **Page names** (`src/config/pages.ts`): each page's name is said once, in the content area: `PageHeader` (`src/components/layout/page-header.tsx`) or `SettingsSection level={1}` renders the `h1` from `PAGES`, the route's `page.tsx` sets the document title with `pageMetadata(id)` ("Chambers | Juris AI"), and the sidebar and settings nav labels read the same names. A name that comes with the data (a conversation, a matter, a document) sets the document title with `useDocumentTitle`. The conversation's title and its actions (Pin, memory) sit in `ConversationHeader` above the message list.
- **Sidebar** (`conversation-sidebar.tsx`): New chat, Search, Library, Matters, and Chambers as matching `NavItem` rows. Matters opens `/matters`; Chambers opens `/chambers`. Pinned stays visible and collapsible. Chats and tasks preview 8 items, then Show more. The list is newest first under date headings (Today, Yesterday, Previous 7 days, Older, by local day of `updated_at`; empty groups left out; `src/features/conversations/date-groups.ts`). Each conversation row has a message icon. Only that list scrolls; the profile block stays pinned. Row menus portal to the right of the “…” button. The logo is a row like the nav rows (mark in the icon column, links to `/app`). The sidebar collapses to an icon rail on desktop, where the mark alone is the expand button (tooltip "Juris AI"; ⌘/Ctrl+B also toggles) and becomes an overlay drawer below 768px. New chat navigates to `/app` and does not POST a conversation.
- **Chambers** (`/chambers`, formerly Dashboard; `/dashboard` redirects): recent conversations (`GET /conversations`, newest `updated_at` first), device-local matters (with the storage info icon), and a 7-day activity list counted from conversation `updated_at` only (a chat counts once, on its last active day; with more than one page of chats it says how many it is based on). Each section has loading, empty, and error states. Usage numbers live on `/settings/usage`, not here. Sign-in still lands on `/app`.
- **Library** (`/library`): a gallery. The header holds the title, search and Upload; below it, type filter chips built from the file types in the library (All, PDF, DOC, …, with counts; shown when there are two or more types), Sort (Recent, Name) and a persisted grid/list toggle. The grid is 1, 2, 3 and 4 columns (`sm`, `lg`, `xl`). Each card is one link (thumbnail or type icon, name clamped to 2 lines, type badge, size, "Added 3 days ago" from `created_at`, ingestion status) that lifts and outlines on hover, with a `…` menu: Open, Rename, Download, Add to matter, Delete. Download saves the stored bytes (`content()`), or says it isn't available yet. 24 cards show at first, and "Show more (N)" adds 24; a new search, filter or sort starts again from the first 24. Loading shows skeleton cards. Thumbnails use `thumbnail_url` when the API sends one, otherwise a client-side first-page render for PDFs the browser already has, otherwise a file-type icon. Missing HTTP thumbnail and download routes are listed under Backend gaps.
- **Matters** (`/matters`): title, search (name and description), New matter and Sort (Recent activity, Name, Created; `src/features/matters/format.ts`), then a 1/2/3-column grid of cards: name, one line of description, document and chat counts, and "Active 2 hours ago" from `updated_at`. Matters have no client, court or members fields, so the cards and the detail page show none. A matter (`/matters/{id}`) has two columns from `lg`: chats and the composer on the left; instructions and knowledge in a right panel that "Hide details" collapses. Below `lg` the panel is a drawer opened by "Details" (Escape or the backdrop closes it, and focus returns to the button).
- **Chat** (`features/chat/components/`): `max-w-chat` (768px) column; assistant prose without a bubble (markdown, code and tables); user bubble right-aligned, `max-w-[80%]`. Under each answer an action row (`Answer actions`): Copy, Retry on the newest finished answer (asks the same question again, as a failed turn's Retry does; `retryableTurn(…, { finished: true })`), and Good / Bad response. There is no feedback endpoint, so the marks stay on this device (`juris:{userId}:answer-feedback`, `src/features/chat/feedback.ts`) and nothing is sent. The newest answer's row is always shown; older ones show on hover or focus (always on touch screens). Citations are small chips under the answer. While a turn streams, a one-line status (`data-stream-status`, `role="status"`) names the phase ("Planning the research…", "Drafting the answer…") with the elapsed time. The composer is rounded (24px) and grows with the text up to 40% of the viewport, then scrolls inside; Enter sends, Shift+Enter adds a line; attach, the answer-model picker (`ComposerModelPicker`: the same choice as Settings → Models → Answer model, saved at once; shown only while users may pick their own models), and Send / Stop. Stop and Send are separate elements (`key`): a stop settles before the click's default action, and a reused element had already turned into the submit button, so the question was sent again. The legal disclaimer sits under it. An empty conversation (`/app`) centres the greeting, the composer and 4 starter chips. One vertical scroll area, the message list (`flex-1 min-h-0 overflow-y-auto` in the shell's `h-dvh` column): the conversation header and the composer stay put and the document never scrolls (`html[data-shell-ready]` is `overflow: hidden`). The list follows new messages and the streaming draft only while it is at the bottom, scrolling itself (`scrollTo`, never `scrollIntoView`, which also moved its ancestors); a reader who scrolled up stays put and gets "Scroll to bottom". With the on-screen keyboard up the composer stays above it: `interactiveWidget: "resizes-content"` (Chrome) and `useKeyboardViewport` (`--app-height`, iOS Safari). `tests/layout/conversation-scroll.spec.ts`.
- **Panel** (`side-panel.tsx`): resizable right rail on desktop, full-screen sheet on mobile (citations / sources).
- **Settings tabs** (`src/features/settings/components/settings-tabs.tsx`, `src/components/ui/tabs.tsx`): Usage, Models and System are separate pages, each split into tabs so a tab fits a 1280×800 screen without a page scrollbar (only a long table scrolls, in its own `max-h-96` container marked `data-scroll-table`). Usage: Overview, Today, and for managers Limits (per-user limits in a collapsible section) and By user. Models: My models, and for managers Defaults and API keys. System: Retrieval, Routing (routing and planner), Local model, Local tuning (`SYSTEM_TABS` in `src/features/settings/sections.ts`). The URL holds the tab (`?tab=today`); an unknown or missing tab shows the first. Tabs are links (`role="tab"`, arrow keys, Home/End, roving focus). A field with unsaved changes registers through `useUnsavedChange` (`src/features/settings/unsaved-changes.tsx`), and switching tabs then asks "Discard unsaved changes?" first. `tests/layout/settings-tabs.spec.ts` checks the URL sync, the fit at 1280×800, the keyboard and the prompt.
- **Pages**: every workspace page (Chambers, Library, a document, Matters, a matter, Approvals, every Settings page) sits in `PageContainer` (`src/components/layout/page-container.tsx`): `max-w-5xl` (`PAGE_MAX_WIDTH`), Chambers' padding `px-4 sm:px-8` (`PAGE_GUTTER`, 16px then 32px from 640px), `py-8`, and its own vertical scroller (Settings: `scroll={false}`, the layout's `<main>` scrolls). No page sets its own padding or max-width. Full-bleed views (the conversation, `/app`, the composer) put `PAGE_GUTTER` on their content edges and mark them `data-page-gutter`; the chat column keeps `max-w-chat` inside it. `tests/layout/consistency.spec.ts` checks the padding on every main page at 375 and 1280px.
