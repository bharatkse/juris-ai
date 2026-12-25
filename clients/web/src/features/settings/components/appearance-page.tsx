"use client";

import { useEffect, useState } from "react";

import { SettingRow, SettingsSection } from "@/components/ui/setting-row";
import { Switch } from "@/components/ui/switch";
import { useTheme } from "@/features/theme/provider";
import { PAGES } from "@/config/pages";

export function AppearancePage() {
  const { theme, setTheme, resolvedTheme } = useTheme();
  // The stored theme is unknown while prerendering; hydration keeps the
  // server's aria-checked, so render the real state only after mount.
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const current =
    theme === "dark" || theme === "light"
      ? theme
      : resolvedTheme === "dark" || resolvedTheme === "light"
        ? resolvedTheme
        : "light";

  return (
    <SettingsSection
      level={1}
      title={PAGES.appearance.title}
      description="How Juris AI looks in this browser."
    >
      <SettingRow
        label="Theme"
        description="Light uses a pure white canvas. Dark uses a soft charcoal surface."
      >
        <Switch
          checked={mounted && current === "dark"}
          disabled={!mounted}
          label="Dark theme"
          onCheckedChange={(checked) => setTheme(checked ? "dark" : "light")}
        />
      </SettingRow>
    </SettingsSection>
  );
}
