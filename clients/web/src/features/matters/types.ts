export interface Matter {
  id: string;
  name: string;
  description: string;
  instructions: string;
  conversation_ids: string[];
  document_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface MatterDraft {
  name: string;
  description?: string;
  instructions?: string;
}

export interface MatterRepository {
  readonly persistence: "http" | "local";
  list(): Promise<Matter[]>;
  get(id: string): Promise<Matter>;
  create(draft: MatterDraft): Promise<Matter>;
  update(id: string, draft: Partial<MatterDraft>): Promise<Matter>;
  delete(id: string): Promise<void>;
  addConversation(matterId: string, conversationId: string): Promise<Matter>;
  removeConversation(
    matterId: string,
    conversationId: string,
  ): Promise<Matter>;
  addDocument(matterId: string, documentId: string): Promise<Matter>;
  removeDocument(matterId: string, documentId: string): Promise<Matter>;
}
