# Library thumbnails and file bytes

The document list contract in [documents.md](documents.md) has no thumbnail field and no file download. The web client therefore:

1. Uses `thumbnail_url` when a document payload includes one.
2. Renders the first PDF page in the browser only when it already has the file bytes (local uploads stored in IndexedDB).
3. Shows a file-type icon when neither source is available.

FastAPI does not implement either route below. Do not call them until they exist; the HTTP document adapter returns `content()` as `null` and does not invent a thumbnail URL.

| Method | Path | Response |
|---|---|---|
| GET | `/documents/{id}/thumbnail` | image (`image/webp` or `image/png`), or the list payload includes `thumbnail_url` |
| GET | `/documents/{id}/content` | the original file bytes (`Content-Type` matches `mime`) |

Optional list fields: `thumbnail_url` (string or null), `status` (`processing` \| `ready` \| `failed`), `version` (cache key, changes when the file bytes change).

`PATCH /documents/{id}` with `{ "name": string }` renames a document. The local adapter implements it; the HTTP adapter calls this path and surfaces the error when the route is missing.
