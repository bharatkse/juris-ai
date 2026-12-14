import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

import { COPY } from "@/constants/copy";
import { FONT_SIZE_TOKENS } from "@/config/typography";
import { renameLegacyMatterPath } from "@/lib/legacy-routes";

export const LEGAL_DISCLAIMER = COPY.legalDisclaimer;

const twMerge = extendTailwindMerge({
  extend: { classGroups: { "font-size": [{ text: [...FONT_SIZE_TOKENS] }] } },
});

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

export function getSafeNextPath(
  candidate: string | null | undefined,
  fallback = "/app",
): string {
  if (!candidate || !candidate.startsWith("/") || candidate.startsWith("//")) {
    return fallback;
  }

  if (candidate.includes("\\") || /[\u0000-\u001F]/u.test(candidate)) {
    return fallback;
  }

  try {
    const parsed = new URL(
      renameLegacyMatterPath(candidate),
      "https://juris.local",
    );
    if (
      parsed.origin !== "https://juris.local" ||
      parsed.pathname !== "/app" &&
      !parsed.pathname.startsWith("/app/") &&
      parsed.pathname !== "/settings" &&
      !parsed.pathname.startsWith("/settings/") &&
      parsed.pathname !== "/dashboard" &&
      parsed.pathname !== "/matters" &&
      !parsed.pathname.startsWith("/matters/")
    ) {
      return fallback;
    }

    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return fallback;
  }
}

export function getInitials(
  firstName?: string | null,
  lastName?: string | null,
  email?: string | null,
): string {
  const initials = [firstName, lastName]
    .filter((part): part is string => Boolean(part?.trim()))
    .map((part) => part.trim().charAt(0).toUpperCase())
    .join("");

  if (initials) {
    return initials.slice(0, 2);
  }

  return email?.trim().charAt(0).toUpperCase() || "J";
}
