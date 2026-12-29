import {
  deleteDocumentFile,
  getDocumentFile,
  putDocumentFile,
} from "@/features/documents/files";
import type {
  DocumentRepository,
  LibraryDocument,
} from "@/features/documents/types";
import {
  browserStorage,
  readVersioned,
  userStoreKey,
  writeVersioned,
} from "@/lib/local-store";

const FEATURE = "documents";
const VERSION = 1;

function requireStorage(): Storage {
  const storage = browserStorage();
  if (!storage) {
    throw new Error("Local storage is not available in this browser.");
  }
  return storage;
}

function load(userId: string): LibraryDocument[] {
  return readVersioned(
    requireStorage(),
    userStoreKey(userId, FEATURE),
    [] as LibraryDocument[],
    { version: VERSION },
  );
}

function save(userId: string, items: LibraryDocument[]): void {
  writeVersioned(
    requireStorage(),
    userStoreKey(userId, FEATURE),
    items,
    VERSION,
  );
}

export function createLocalDocumentRepository(
  userId: string,
): DocumentRepository {
  return {
    persistence: "local",
    async list() {
      return load(userId);
    },
    async add(meta) {
      const createdAt = new Date().toISOString();
      const doc: LibraryDocument = {
        id: globalThis.crypto.randomUUID(),
        name: meta.name,
        mime: meta.mime,
        size: meta.size,
        created_at: createdAt,
        status: "ready",
        version: createdAt,
      };
      if (meta.file) {
        await putDocumentFile(userId, doc.id, meta.file);
      }
      save(userId, [doc, ...load(userId)]);
      return doc;
    },
    async rename(id, name) {
      const nextName = name.trim();
      if (!nextName) throw new Error("A document name is required.");
      const items = load(userId);
      const current = items.find((item) => item.id === id);
      if (!current) throw new Error("Document not found.");
      const updated: LibraryDocument = { ...current, name: nextName };
      save(
        userId,
        items.map((item) => (item.id === id ? updated : item)),
      );
      return updated;
    },
    async remove(id) {
      save(
        userId,
        load(userId).filter((item) => item.id !== id),
      );
      await deleteDocumentFile(userId, id);
    },
    content(id) {
      return getDocumentFile(userId, id);
    },
  };
}
