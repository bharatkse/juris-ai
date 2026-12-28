# Memory API

Shipped: `GET/PUT /memory/settings`, `GET /memory/items`,
`GET /memory/items/{id}`, `DELETE /memory/items/{id}`, and since JA-118
`POST /memory/items`, `PATCH /memory/items/{id}` and `DELETE /memory/items`
(clear all, leaving the setting on). Contract:
[`services/juris-api/docs/api.md`](../../../../services/juris-api/docs/api.md#memory).

How the web client uses them (`src/features/memory/adapters/http.ts`):

- **One field.** The server stores one line per memory (whitespace collapsed,
  at most 300 characters), so in `http` mode the editor has a single text
  field with a character count, not title + body. Device (`local`) memory
  keeps title + body.
- **Kind.** The editor offers `fact` (the default), `preference` and
  `profile`, the server's `UserMemoryKindEnum`. There is no `note`.
- **Create** treats `201` (new) and `200` (you already had this text) as
  success.
- **Clear all** is one `DELETE /memory/items`; it no longer turns memory off
  and on again.
- **Errors.** `409 MEMORY_DISABLED` (memory turned off, e.g. in another tab)
  shows "Memory is off" with a link to the memory settings. Other `409`s and
  every `422` show the server's message in the form, which stays open.
