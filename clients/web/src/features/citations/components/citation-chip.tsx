import { BookOpenText } from "lucide-react";

import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import { cn } from "@/lib/utils";

export function CitationChip({
  index,
  title,
  selected = false,
  onClick,
}: {
  index: number;
  title: string;
  selected?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={`Open citation ${index + 1}: ${title}`}
      aria-pressed={selected}
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 rounded-full border px-3 py-1.5 font-sans text-caption text-citation-foreground outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        selected
          ? "border-primary bg-citation"
          : "border-primary/35 bg-citation/65 hover:border-primary",
      )}
      onClick={onClick}
    >
      <BookOpenText
        className={cn(ICON_SIZES.chip, "shrink-0")}
        strokeWidth={ICON_STROKE}
        aria-hidden="true"
      />
      <span className="truncate">
        [{index + 1}] {title}
      </span>
    </button>
  );
}
