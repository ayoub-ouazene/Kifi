"use client";

import { useState } from "react";
import {
  Info,
  PauseCircle,
  PlayCircle,
  Search,
  ShieldCheck,
} from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/components/providers";
import {
  ACTIVE_PLATFORMS,
  USE_MOCKS,
  describeBlockReason,
  isSavedContactPaused,
  resolveEffectiveStatus,
} from "@/lib/api/client";
import type { Platform } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, formatRelativeTime, platformLabel } from "@/lib/utils";

export default function ControlsPage() {
  const {
    data,
    setGlobalPaused,
    setPlatformPaused,
    toggleContactPaused,
  } = useWorkspace();
  const { notify } = useToast();

  const [search, setSearch] = useState("");
  const [platformFilter, setPlatformFilter] = useState<Platform | "all">("all");
  const [pausedOnly, setPausedOnly] = useState(false);

  const filteredContacts = data.overview.contacts.filter((contact) => {
    const matchesPlatform =
      platformFilter === "all" || contact.platform === platformFilter;
    const effective = resolveEffectiveStatus(data.overview, contact);
    const matchesPaused = !pausedOnly || !effective.allowed;
    const q = search.trim().toLowerCase();
    const matchesQuery =
      !q ||
      contact.display_name.toLowerCase().includes(q) ||
      contact.contact_id.toLowerCase().includes(q) ||
      (contact.handle ?? "").toLowerCase().includes(q) ||
      (contact.wa_id ?? "").toLowerCase().includes(q);
    return matchesPlatform && matchesPaused && matchesQuery;
  });

  const savedPausedCount = data.overview.contacts.filter((c) =>
    isSavedContactPaused(c),
  ).length;
  const effectivePausedCount = data.overview.contacts.filter(
    (c) => !resolveEffectiveStatus(data.overview, c).allowed,
  ).length;

  return (
    <div className="space-y-6">
      <div>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
          3-Level Precedence Engine
        </p>
        <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
          Auto-Reply Controls
        </h1>
        <p className="mt-1 text-[14px] text-ink-muted">
          Three-level priority: <strong>Global → Platform → Contact</strong>. Higher switches pause replies immediately without overwriting individual contact preferences underneath.
        </p>
      </div>

      {/* Level 1: Global Switch */}
      <section
        className={cn(
          "flex flex-col gap-4 rounded-2xl border p-5 sm:flex-row sm:items-center sm:justify-between",
          data.overview.global_paused
            ? "border-[#e7bec2] bg-crimson-soft"
            : "border-line bg-surface",
        )}
      >
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="obsidian" className="font-mono text-[10px]">LEVEL 1</Badge>
            <h2 className="text-[16px] font-semibold text-ink">
              Global Auto-Reply Switch
            </h2>
          </div>
          <p className="text-[13px] text-ink-muted">
            {data.overview.global_paused
              ? "Paused globally — every platform and contact is blocked until resumed."
              : `Active — ${effectivePausedCount} effective pauses (${savedPausedCount} saved on individual contacts).`}
          </p>
        </div>

        <div className="flex items-center gap-3 shrink-0">
          <Button
            variant={data.overview.global_paused ? "dark" : "outline"}
            size="sm"
            disabled={!USE_MOCKS}
            onClick={() => {
              const next = !data.overview.global_paused;
              setGlobalPaused(next);
              notify({
                title: next ? "Global pause enabled" : "Global pause lifted",
                description: next
                  ? "Platform & contact preferences remain preserved."
                  : "Contacts paused manually or by platform remain paused.",
                variant: next ? "warning" : "success",
              });
            }}
          >
            {data.overview.global_paused ? (
              <>
                <PlayCircle className="h-3.5 w-3.5" />
                Resume All
              </>
            ) : (
              <>
                <PauseCircle className="h-3.5 w-3.5" />
                Pause All
              </>
            )}
          </Button>
        </div>
      </section>

      {/* Level 2: Per-platform switches */}
      <section className="space-y-3">
        <div className="flex items-center gap-2">
          <Badge tone="neutral" className="font-mono text-[10px]">LEVEL 2</Badge>
          <h2 className="font-display text-[18px] font-semibold text-ink">
            Platform Switches
          </h2>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {ACTIVE_PLATFORMS.map((platform) => {
            const isPaused = data.overview.platform_paused[platform];
            const contactsCount = data.overview.contacts.filter(
              (c) => c.platform === platform,
            ).length;
            const savedCount = data.overview.contacts.filter(
              (c) => c.platform === platform && isSavedContactPaused(c),
            ).length;

            return (
              <div
                key={platform}
                className={cn(
                  "rounded-2xl border p-4 transition-colors",
                  isPaused
                    ? "border-[#e4cfa1] bg-brass-soft/65"
                    : "border-line bg-surface",
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={cn(
                      "inline-flex h-8 w-8 items-center justify-center rounded-xl",
                      platformTint(platform),
                    )}
                  >
                    <PlatformIcon platform={platform} />
                  </span>
                  <Switch
                    checked={!isPaused}
                    disabled={!USE_MOCKS}
                    onCheckedChange={(enabled) => {
                      setPlatformPaused(platform, !enabled);
                      notify({
                        title: enabled
                          ? `${platformLabel(platform)} resumed`
                          : `${platformLabel(platform)} paused`,
                        description:
                          "Saved per-contact states underneath were not modified.",
                        variant: enabled ? "success" : "warning",
                      });
                    }}
                    aria-label={`Toggle ${platformLabel(platform)} auto-reply`}
                  />
                </div>
                <p className="mt-3 text-[14.5px] font-semibold text-ink">
                  {platformLabel(platform)}
                </p>
                <p className="mt-0.5 text-[12px] text-ink-muted">
                  {isPaused ? "Paused (blocks all contacts)" : "On"} · {contactsCount} contacts ({savedCount} saved paused)
                </p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Cross-platform isolation callout */}
      {data.overview.contacts.length > 0 && (
        <div className="flex items-start gap-3 rounded-xl border border-line-strong bg-surface-2/65 px-4 py-3 text-[12.5px] text-ink-muted">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
          <p>
            <strong>Per-channel isolation:</strong> Contacts with the same name across platforms (like <strong>Ahmed</strong> on Instagram and <strong>Ahmed</strong> on Telegram) are tracked separately per channel, so pausing one never pauses the other.
          </p>
        </div>
      )}

      {/* Level 3: Per-contact table */}
      <section className="rounded-2xl border border-line bg-surface overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-line p-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-2">
            <Badge tone="neutral" className="font-mono text-[10px]">LEVEL 3</Badge>
            <h2 className="font-display text-[18px] font-semibold text-ink">
              Contact-on-Platform Overrides
            </h2>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                dir="auto"
                placeholder="Search contact name or handle..."
                className="h-9 w-48 sm:w-56 rounded-xl border border-line-strong bg-paper pl-8 pr-3 text-[12.5px] focus:border-accent"
              />
            </div>
            <select
              value={platformFilter}
              onChange={(e) => setPlatformFilter(e.target.value as Platform | "all")}
              aria-label="Filter contacts by platform"
              className="h-9 rounded-xl border border-line-strong bg-paper px-3 text-[12.5px] focus:border-accent"
            >
              <option value="all">All platforms</option>
              {ACTIVE_PLATFORMS.map((p) => (
                <option key={p} value={p}>
                  {platformLabel(p)}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => setPausedOnly((v) => !v)}
              className={cn(
                "h-9 rounded-xl border px-3 text-[12.5px] font-medium transition-colors cursor-pointer",
                pausedOnly
                  ? "border-ink bg-ink text-paper"
                  : "border-line-strong bg-paper text-ink-muted hover:bg-surface-2",
              )}
            >
              Paused only
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[780px] text-left text-[13px]">
            <thead className="border-b border-line bg-paper font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
              <tr>
                <th className="px-5 py-3">Contact</th>
                <th className="px-4 py-3">Platform</th>
                <th className="px-4 py-3">Account ID</th>
                <th className="px-4 py-3">Contact Preference</th>
                <th className="px-4 py-3">Active Status</th>
                <th className="px-5 py-3 text-right">Contact Toggle</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {filteredContacts.map((contact) => {
                const effective = resolveEffectiveStatus(data.overview, contact);
                const savedPaused = isSavedContactPaused(contact);

                return (
                  <tr
                    key={`${contact.workspace_id}:${contact.platform}:${contact.contact_id}`}
                    className="transition-colors hover:bg-paper/70"
                  >
                    <td className="px-5 py-3.5">
                      <p dir="auto" className="font-semibold text-ink">{contact.display_name}</p>
                      <p
                        dir="auto"
                        className="mt-0.5 max-w-[210px] truncate text-[12px] text-ink-muted"
                      >
                        {contact.last_message_preview}
                      </p>
                      <p className="font-mono text-[10.5px] text-ink-subtle">
                        {formatRelativeTime(contact.last_message_at)}
                      </p>
                    </td>
                    <td className="px-4 py-3.5">
                      <span
                        className={cn(
                          "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11.5px] font-medium",
                          platformTint(contact.platform),
                        )}
                      >
                        <PlatformIcon platform={contact.platform} className="h-3.5 w-3.5" />
                        {platformLabel(contact.platform)}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 font-mono text-[11.5px]">
                      <p className="text-ink truncate max-w-[190px]" title={contact.contact_id}>
                        {contact.contact_id}
                      </p>
                      {contact.platform === "whatsapp" && (
                        <p className="text-ink-subtle text-[10.5px]">
                          {contact.wa_id ? `Phone ID: ${contact.wa_id}` : "Business-scoped username (no phone)"}
                        </p>
                      )}
                      {contact.handle && contact.platform !== "whatsapp" && (
                        <p className="text-ink-subtle text-[10.5px]">{contact.handle}</p>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      {contact.status === "paused_manual" ? (
                        <Badge tone="brass">Saved: Paused</Badge>
                      ) : contact.status === "paused_until" ? (
                        <Badge tone="brass">Saved: Snoozed</Badge>
                      ) : (
                        <Badge tone="neutral">Saved: Active</Badge>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="space-y-1">
                        <Badge tone={effective.allowed ? "sage" : "crimson"}>
                          <ShieldCheck className="h-3 w-3" />
                          {effective.allowed ? "Replying" : "Paused"}
                        </Badge>
                        {!effective.allowed && (
                          <p className="text-[11px] text-ink-muted">
                            {describeBlockReason(effective, platformLabel(contact.platform))}
                          </p>
                        )}
                      </div>
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <div className="inline-flex items-center gap-2">
                        <span className="text-[11.5px] text-ink-subtle">
                          {savedPaused ? "Paused" : "Active"}
                        </span>
                        <Switch
                          checked={!savedPaused}
                          disabled={!USE_MOCKS}
                          onCheckedChange={() => {
                            toggleContactPaused({
                              workspace_id: contact.workspace_id,
                              platform: contact.platform,
                              contact_id: contact.contact_id,
                            });
                            notify({
                              title: `${contact.display_name} (${platformLabel(contact.platform)}) updated`,
                              description: !savedPaused
                                ? "Auto-reply paused for this contact."
                                : "Auto-reply resumed (higher platform/global pauses still apply).",
                              variant: "info",
                            });
                          }}
                          aria-label={`Toggle saved auto-reply state for ${contact.display_name} on ${platformLabel(contact.platform)}`}
                        />
                      </div>
                    </td>
                  </tr>
                );
              })}
              {filteredContacts.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-5 py-10 text-center text-ink-muted">
                    {data.overview.contacts.length === 0
                      ? USE_MOCKS
                        ? "No contacts loaded."
                        : "No live contacts yet — controls activate once channels and webhooks are connected."
                      : "No contacts match your current filters."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
