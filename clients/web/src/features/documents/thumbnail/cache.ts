export interface ThumbnailCache {
  get(key: string): Promise<Blob | null>;
  set(key: string, blob: Blob): Promise<void>;
}

export function createMemoryThumbnailCache(): ThumbnailCache {
  const store = new Map<string, Blob>();
  return {
    async get(key) {
      return store.get(key) ?? null;
    },
    async set(key, blob) {
      store.set(key, blob);
    },
  };
}

const DB_NAME = "juris-library-thumbs";
const STORE = "thumbs";

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE)) {
        request.result.createObjectStore(STORE);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(request.error ?? new Error("IndexedDB failed"));
  });
}

export function createIndexedDbThumbnailCache(): ThumbnailCache {
  return {
    async get(key) {
      try {
        const db = await openDb();
        try {
          const blob = await new Promise<Blob | undefined>(
            (resolve, reject) => {
              const tx = db.transaction(STORE, "readonly");
              const request = tx.objectStore(STORE).get(key);
              request.onsuccess = () =>
                resolve(request.result as Blob | undefined);
              request.onerror = () => reject(request.error);
            },
          );
          return blob ?? null;
        } finally {
          db.close();
        }
      } catch {
        return null;
      }
    },
    async set(key, blob) {
      try {
        const db = await openDb();
        try {
          await new Promise<void>((resolve, reject) => {
            const tx = db.transaction(STORE, "readwrite");
            const request = tx.objectStore(STORE).put(blob, key);
            request.onsuccess = () => resolve();
            request.onerror = () => reject(request.error);
          });
        } finally {
          db.close();
        }
      } catch {
        /* cache misses stay correct */
      }
    },
  };
}
