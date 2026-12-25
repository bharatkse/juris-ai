"use client";

import { useCallback, useEffect, useState } from "react";

import { useCurrentUser } from "@/features/auth/use-current-user";
import {
  browserStorage,
  readVersioned,
  userStoreKey,
  writeVersioned,
} from "@/lib/local-store";

export type AnswerFeedback = "good" | "bad";

const FEATURE = "answer-feedback";
/** The newest answers kept; older marks drop off. */
const MAX_ENTRIES = 500;

type Store = Record<string, AnswerFeedback>;

/**
 * Good/bad marks on answers, kept on this device per user (there is no
 * feedback endpoint yet, so nothing is sent). Clicking the same mark again
 * clears it.
 */
export function useAnswerFeedback(): {
  feedback: Store;
  mark: (messageId: string, value: AnswerFeedback) => void;
} {
  const user = useCurrentUser();
  const userId = user.data?.id;
  const [feedback, setFeedback] = useState<Store>({});

  useEffect(() => {
    const storage = browserStorage();
    if (!storage || !userId) return;
    setFeedback(
      readVersioned<Store>(storage, userStoreKey(userId, FEATURE), {}),
    );
  }, [userId]);

  const mark = useCallback(
    (messageId: string, value: AnswerFeedback) => {
      setFeedback((current) => {
        const next = { ...current };
        if (next[messageId] === value) delete next[messageId];
        else next[messageId] = value;
        const keys = Object.keys(next);
        for (const key of keys.slice(0, Math.max(0, keys.length - MAX_ENTRIES)))
          delete next[key];
        const storage = browserStorage();
        if (storage && userId)
          writeVersioned(storage, userStoreKey(userId, FEATURE), next);
        return next;
      });
    },
    [userId],
  );

  return { feedback, mark };
}
