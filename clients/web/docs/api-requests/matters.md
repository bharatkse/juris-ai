# Matters API (proposed)

Not implemented on FastAPI. The web client uses `NEXT_PUBLIC_FEATURE_MATTERS_BACKEND=local` until these routes exist.

The UI calls these "matters"; the proposed paths keep the `projects` name (the web client's HTTP adapter calls `/api/backend/projects`) until the backend settles the resource name.

Conversations stay scoped by `conversation_id`. Do not add `allowed_document_ids`.

## `Matter`

```json
{
  "id": "string",
  "name": "string",
  "description": "string",
  "instructions": "string",
  "conversation_ids": ["string"],
  "document_ids": ["string"],
  "created_at": "date-time",
  "updated_at": "date-time"
}
```

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/projects` | — | `Matter[]` |
| POST | `/projects` | `{ name, description?, instructions? }` | `Matter` |
| GET | `/projects/{id}` | — | `Matter` |
| PATCH | `/projects/{id}` | `{ name?, description?, instructions? }` | `Matter` |
| DELETE | `/projects/{id}` | — | 204 |
| POST | `/projects/{id}/conversations` | `{ conversation_id }` | `Matter` |
| DELETE | `/projects/{id}/conversations/{conversation_id}` | — | `Matter` |
| POST | `/projects/{id}/documents` | `{ document_id }` | `Matter` |
| DELETE | `/projects/{id}/documents/{document_id}` | — | `Matter` |
