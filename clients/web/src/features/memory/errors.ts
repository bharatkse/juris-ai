import { ApiError } from "@/lib/api/errors";

/**
 * How the memory editor shows a failed save:
 * - `disabled`: memory was turned off (e.g. in another tab); say so and link
 *   to the memory settings.
 * - `inline`: the server refused the text (too long, empty, personal
 *   details, a duplicate, the memory limit); its message is written for the
 *   user, so show it in the form.
 * - `toast`: anything else.
 */
export type MemorySaveError =
  | { kind: "disabled" }
  | { kind: "inline"; message: string }
  | { kind: "toast"; message: string };

export function memorySaveError(error: unknown): MemorySaveError {
  if (error instanceof ApiError) {
    if (error.code === "MEMORY_DISABLED") return { kind: "disabled" };
    if (error.httpStatus === 422 || error.httpStatus === 409) {
      return { kind: "inline", message: error.message };
    }
  }
  return {
    kind: "toast",
    message: error instanceof Error ? error.message : "Could not save.",
  };
}
