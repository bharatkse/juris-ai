const DB_NAME = "juris-library";
const DB_VERSION = 1;
const FILE_STORE = "files";

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(FILE_STORE)) {
        db.createObjectStore(FILE_STORE);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(request.error ?? new Error("IndexedDB failed"));
  });
}

function fileKey(userId: string, id: string): string {
  return `${userId}:${id}`;
}

async function withStore<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const db = await openDb();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(FILE_STORE, mode);
      const request = run(tx.objectStore(FILE_STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () =>
        reject(request.error ?? new Error("IndexedDB failed"));
    });
  } finally {
    db.close();
  }
}

export function putDocumentFile(
  userId: string,
  id: string,
  file: Blob,
): Promise<void> {
  return withStore("readwrite", (store) =>
    store.put(file, fileKey(userId, id)),
  ).then(() => undefined);
}

export function getDocumentFile(
  userId: string,
  id: string,
): Promise<Blob | null> {
  return withStore<Blob | undefined>("readonly", (store) =>
    store.get(fileKey(userId, id)),
  ).then((file) => file ?? null);
}

export function deleteDocumentFile(userId: string, id: string): Promise<void> {
  return withStore("readwrite", (store) =>
    store.delete(fileKey(userId, id)),
  ).then(() => undefined);
}
