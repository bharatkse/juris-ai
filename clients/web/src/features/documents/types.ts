export type IngestionStatus = "processing" | "ready" | "failed";

export interface LibraryDocument {
  id: string;
  name: string;
  mime: string;
  size: number;
  created_at: string;
  thumbnail_url?: string | null;
  status?: IngestionStatus;
  version?: string;
}

export interface NewDocument {
  name: string;
  mime: string;
  size: number;
  file?: Blob;
}

export interface DocumentRepository {
  readonly persistence: "http" | "local";
  list(): Promise<LibraryDocument[]>;
  add(meta: NewDocument): Promise<LibraryDocument>;
  rename(id: string, name: string): Promise<LibraryDocument>;
  remove(id: string): Promise<void>;
  content(id: string): Promise<Blob | null>;
}
