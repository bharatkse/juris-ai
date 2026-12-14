import type {
  Matter,
  MatterDraft,
  MatterRepository,
} from "@/features/matters/types";
import {
  browserStorage,
  readVersioned,
  userStoreKey,
  writeVersioned,
} from "@/lib/local-store";

const FEATURE = "matters";
/** Key before Projects were renamed Matters; moved on first read. */
const LEGACY_FEATURE = "projects";
const VERSION = 1;

/** Moves `juris:<user>:projects` to `juris:<user>:matters` (unless it exists). */
export function migrateLegacyMatters(storage: Storage, userId: string): void {
  const legacyKey = userStoreKey(userId, LEGACY_FEATURE);
  const legacy = storage.getItem(legacyKey);
  if (legacy === null) return;
  const key = userStoreKey(userId, FEATURE);
  if (storage.getItem(key) === null) storage.setItem(key, legacy);
  storage.removeItem(legacyKey);
}

function nowIso(): string {
  return new Date().toISOString();
}

function requireStorage(): Storage {
  const storage = browserStorage();
  if (!storage) {
    throw new Error("Local storage is not available in this browser.");
  }
  return storage;
}

function load(userId: string): Matter[] {
  const storage = requireStorage();
  migrateLegacyMatters(storage, userId);
  return readVersioned(
    storage,
    userStoreKey(userId, FEATURE),
    [] as Matter[],
    { version: VERSION },
  );
}

function save(userId: string, matters: Matter[]): void {
  writeVersioned(
    requireStorage(),
    userStoreKey(userId, FEATURE),
    matters,
    VERSION,
  );
}

function requireMatter(matters: Matter[], id: string): Matter {
  const matter = matters.find((item) => item.id === id);
  if (!matter) {
    throw new Error(`Matter ${id} was not found.`);
  }
  return matter;
}

function replace(matters: Matter[], next: Matter): Matter[] {
  return matters.map((item) => (item.id === next.id ? next : item));
}

export function createLocalMatterRepository(userId: string): MatterRepository {
  return {
    persistence: "local",

    async list() {
      return load(userId).sort(
        (left, right) =>
          new Date(right.updated_at).getTime() -
          new Date(left.updated_at).getTime(),
      );
    },

    async get(id) {
      return requireMatter(load(userId), id);
    },

    async create(draft: MatterDraft) {
      const timestamp = nowIso();
      const matter: Matter = {
        id: globalThis.crypto.randomUUID(),
        name: draft.name.trim() || "Untitled matter",
        description: draft.description?.trim() ?? "",
        instructions: draft.instructions?.trim() ?? "",
        conversation_ids: [],
        document_ids: [],
        created_at: timestamp,
        updated_at: timestamp,
      };
      save(userId, [matter, ...load(userId)]);
      return matter;
    },

    async update(id, draft) {
      const matters = load(userId);
      const current = requireMatter(matters, id);
      const next: Matter = {
        ...current,
        name: draft.name?.trim() || current.name,
        description:
          draft.description === undefined
            ? current.description
            : draft.description.trim(),
        instructions:
          draft.instructions === undefined
            ? current.instructions
            : draft.instructions.trim(),
        updated_at: nowIso(),
      };
      save(userId, replace(matters, next));
      return next;
    },

    async delete(id) {
      save(
        userId,
        load(userId).filter((item) => item.id !== id),
      );
    },

    async addConversation(matterId, conversationId) {
      const matters = load(userId);
      const current = requireMatter(matters, matterId);
      if (current.conversation_ids.includes(conversationId)) return current;
      const next: Matter = {
        ...current,
        conversation_ids: [...current.conversation_ids, conversationId],
        updated_at: nowIso(),
      };
      save(userId, replace(matters, next));
      return next;
    },

    async removeConversation(matterId, conversationId) {
      const matters = load(userId);
      const current = requireMatter(matters, matterId);
      const next: Matter = {
        ...current,
        conversation_ids: current.conversation_ids.filter(
          (id) => id !== conversationId,
        ),
        updated_at: nowIso(),
      };
      save(userId, replace(matters, next));
      return next;
    },

    async addDocument(matterId, documentId) {
      const matters = load(userId);
      const current = requireMatter(matters, matterId);
      if (current.document_ids.includes(documentId)) return current;
      const next: Matter = {
        ...current,
        document_ids: [...current.document_ids, documentId],
        updated_at: nowIso(),
      };
      save(userId, replace(matters, next));
      return next;
    },

    async removeDocument(matterId, documentId) {
      const matters = load(userId);
      const current = requireMatter(matters, matterId);
      const next: Matter = {
        ...current,
        document_ids: current.document_ids.filter((id) => id !== documentId),
        updated_at: nowIso(),
      };
      save(userId, replace(matters, next));
      return next;
    },
  };
}
