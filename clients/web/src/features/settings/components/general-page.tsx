"use client";

import { toast } from "sonner";

import { InfoTip } from "@/components/ui/info-tip";
import { SettingRow, SettingsSection } from "@/components/ui/setting-row";
import { Select } from "@/components/ui/select";
import { COPY } from "@/constants/copy";
import {
  usePreferences,
  usePreferencesPersistence,
  useSavePreferences,
} from "@/features/preferences/queries";
import { PAGES } from "@/config/pages";

export function GeneralPage() {
  const prefs = usePreferences();
  const save = useSavePreferences();
  const persistence = usePreferencesPersistence();

  return (
    <SettingsSection
      level={1}
      title={PAGES.general.title}
      description="Language and time zone for this device."
      info={
        persistence === "local" ? (
          <InfoTip
            label="Where these settings are stored"
            text={COPY.preferencesStorage}
          />
        ) : null
      }
    >
      <SettingRow label="Language" description="UI language for this device.">
        <Select
          className="w-full"
          value={prefs.data?.language ?? "en"}
          onChange={(event) => {
            if (!prefs.data) return;
            void save
              .mutateAsync({ ...prefs.data, language: event.target.value })
              .then(() => toast.success("Language saved."));
          }}
          aria-label="Language"
        >
          <option value="en">English</option>
          <option value="hi">Hindi</option>
        </Select>
      </SettingRow>
      <SettingRow label="Time zone">
        <Select
          className="w-full"
          value={prefs.data?.timezone ?? "Asia/Kolkata"}
          onChange={(event) => {
            if (!prefs.data) return;
            void save.mutateAsync({
              ...prefs.data,
              timezone: event.target.value,
            });
          }}
          aria-label="Time zone"
        >
          <option value="Asia/Kolkata">Asia/Kolkata</option>
          <option value="UTC">UTC</option>
          <option value="America/New_York">America/New_York</option>
        </Select>
      </SettingRow>
    </SettingsSection>
  );
}
