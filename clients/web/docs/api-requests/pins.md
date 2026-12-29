# Pins API (proposed)

Not implemented on FastAPI. Client default: `NEXT_PUBLIC_FEATURE_PINS_BACKEND=local`.

```json
{ "type": "conversation" | "project", "id": "string" }
```

The UI calls projects "matters"; the web client maps `"matter"` to `"project"` on the wire (`features/pins/adapters/http.ts`) until the backend settles the name.

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/pins` | — | `PinItem[]` (user order) |
| PUT | `/pins` | `{ items: PinItem[] }` | `PinItem[]` |
| POST | `/pins/toggle` | `PinItem` | `PinItem[]` |
