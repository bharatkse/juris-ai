"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { NavItem } from "@/components/layout/nav-item";
import { Select } from "@/components/ui/select";
import {
  ICON_SIZES,
  ICON_STROKE,
  ICONS,
  isSettingsPathActive,
  visibleSettingsNav,
} from "@/config/navigation";
import { defaultCapabilities } from "@/features/auth/capabilities";
import { useCapabilities } from "@/features/capabilities/queries";
import {
  DEFAULT_WORKSPACE_ROUTE,
  readWorkspaceRoute,
} from "@/lib/last-workspace-route";

export function SettingsNav() {
  const pathname = usePathname();
  const router = useRouter();
  const server = useCapabilities();
  const items = visibleSettingsNav({
    ...defaultCapabilities(),
    manageSettings: server.data?.can_manage_settings ?? false,
    llmUserOverrides: server.data?.llm_user_overrides ?? false,
    llmUserApiKeys: server.data?.llm_user_api_keys ?? false,
  });
  const active = items.find((item) => isSettingsPathActive(pathname, item.href));
  // Read after mount: sessionStorage does not exist during server rendering.
  const [backHref, setBackHref] = useState(DEFAULT_WORKSPACE_ROUTE);
  useEffect(() => setBackHref(readWorkspaceRoute()), []);

  return (
    <aside className="flex w-full shrink-0 flex-col border-b border-border bg-sidebar md:h-dvh md:w-60 md:border-b-0 md:border-r md:border-sidebar-border">
      <div className="px-2 py-4">
        <Link
          href={backHref}
          className="inline-flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-body text-muted-foreground outline-none hover:bg-hover hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ArrowLeft
            className={ICON_SIZES.inline}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
          Back to chat
        </Link>
      </div>
      <nav aria-label="Settings" className="hidden flex-1 space-y-0.5 overflow-y-auto px-2 pb-4 md:block">
        {items.map((item) => (
          <NavItem
            key={item.id}
            icon={ICONS[item.icon]}
            label={item.label}
            href={item.href}
            active={item.id === active?.id}
          />
        ))}
      </nav>
      <div className="px-4 pb-4 md:hidden">
        <label htmlFor="settings-mobile-nav" className="sr-only">
          Settings section
        </label>
        <Select
          id="settings-mobile-nav"
          className="w-full"
          value={active?.href ?? ""}
          onChange={(event) => router.push(event.target.value)}
        >
          {!active ? (
            <option value="" disabled hidden>
              Choose a section
            </option>
          ) : null}
          {items.map((item) => (
            <option key={item.id} value={item.href}>
              {item.label}
            </option>
          ))}
        </Select>
      </div>
    </aside>
  );
}
