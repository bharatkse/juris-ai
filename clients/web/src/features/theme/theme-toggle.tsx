"use client";

import { useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DEFAULT_THEME, type ThemeMode } from "@/config/theme";
import { useTheme } from "@/features/theme/provider";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";

export function ThemeToggle({ className }: { className?: string }) {
  const { theme, setTheme, resolvedTheme } = useTheme();
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  const current: ThemeMode =
    theme === "dark" || theme === "light"
      ? theme
      : resolvedTheme === "dark" || resolvedTheme === "light"
        ? resolvedTheme
        : DEFAULT_THEME;
  const next: ThemeMode = current === "dark" ? "light" : "dark";

  if (!mounted) {
    return (
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className={className}
        // Same name and role as the other dark-theme switches; checked is
        // unknown until the stored theme is read after mount.
        role="switch"
        aria-checked={false}
        aria-label="Dark theme"
        disabled
      >
        <Sun
          className={ICON_SIZES.inline}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      </Button>
    );
  }

  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className={className}
      role="switch"
      aria-checked={current === "dark"}
      aria-label="Dark theme"
      onClick={() => setTheme(next)}
    >
      {current === "dark" ? (
        <Sun
          className={ICON_SIZES.inline}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      ) : (
        <Moon
          className={ICON_SIZES.inline}
          strokeWidth={ICON_STROKE}
          aria-hidden="true"
        />
      )}
    </Button>
  );
}
