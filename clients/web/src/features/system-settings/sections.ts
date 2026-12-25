import type { SystemSettingValue } from "./api";

export interface SettingsSectionSpec {
  id: string;
  title: string;
  description: string;
  keys: readonly string[];
}

export const SECTIONS: readonly SettingsSectionSpec[] = [
  {
    id: "rag",
    title: "Retrieval (RAG)",
    description: "Search over the indexed legal library, with citations.",
    keys: ["rag.enabled", "rag.min_rerank_score", "rag.rerank_max_candidates", "rag.preload"],
  },
  {
    id: "routing",
    title: "Routing",
    description: "Which model plans each request.",
    keys: ["routing.provider", "routing.local_fallback_to_remote"],
  },
  {
    id: "local-llm",
    title: "Local LLM",
    description: "The Ollama server used for local routing.",
    keys: ["llm.local.base_url", "llm.local.model"],
  },
  {
    id: "local-llm-tuning",
    title: "Local LLM tuning",
    description: "How the local model runs: time allowed, context and memory.",
    keys: [
      "llm.local.timeout_s",
      "llm.local.num_ctx",
      "llm.local.keep_alive",
      "llm.local.think",
    ],
  },
  {
    id: "planner",
    title: "Planner",
    description: "Limits on the planning step.",
    keys: ["planner.timeout_s"],
  },
] as const;

/**
 * Settings → System's tabs, each a few sections that fit a 1280×800 screen
 * without scrolling. Every section is in exactly one tab.
 */
export const SYSTEM_TABS: readonly {
  id: string;
  label: string;
  sections: readonly string[];
}[] = [
  { id: "retrieval", label: "Retrieval", sections: ["rag"] },
  { id: "routing", label: "Routing", sections: ["routing", "planner"] },
  { id: "local", label: "Local model", sections: ["local-llm"] },
  { id: "tuning", label: "Local tuning", sections: ["local-llm-tuning"] },
] as const;

const LABELS: Record<string, string> = {
  "rag.enabled": "Document search",
  "rag.min_rerank_score": "Minimum relevance score",
  "rag.rerank_max_candidates": "Passages scored per search",
  "rag.preload": "Load models at startup",
  "routing.provider": "Routing provider",
  "routing.local_fallback_to_remote": "Fall back to remote planner",
  "llm.local.base_url": "Ollama URL",
  "llm.local.model": "Model",
  "llm.local.timeout_s": "Request timeout (seconds)",
  "llm.local.num_ctx": "Context size (tokens)",
  "llm.local.keep_alive": "Keep model loaded for",
  "llm.local.think": "Thinking mode",
  "planner.timeout_s": "Planner timeout (seconds)",
};

export function labelFor(key: string): string {
  return LABELS[key] ?? key;
}

/** Changes that need an explicit confirmation before they're saved. */
export function needsConfirmation(key: string, value: SystemSettingValue): boolean {
  return (key === "rag.enabled" && value === false) || key === "routing.provider";
}
