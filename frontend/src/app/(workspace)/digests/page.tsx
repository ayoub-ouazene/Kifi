"use client";

import { useState } from "react";
import {
  Clock,
  Copy,
  FileText,
  Filter,
  Sparkles,
  Users,
} from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/components/providers";
import { ACTIVE_PLATFORMS, USE_MOCKS } from "@/lib/api/client";
import type { GroupDigestItem, Platform } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, formatRelativeTime, platformLabel } from "@/lib/utils";

export default function DigestsPage() {
  const { data, generateDemoDigest, toggleDailyDigest } = useWorkspace();
  const { notify } = useToast();

  const [filter, setFilter] = useState<Platform | "all">("all");
  const [hours, setHours] = useState<number>(24);
  const [genPlatform, setGenPlatform] = useState<Platform | "all">("telegram");
  const [groupTitle, setGroupTitle] = useState("");

  const dailyEnabled = data.daily_digest_enabled ?? true;
  const dailyTime = data.daily_digest_time ?? "20:00";

  const items = data.digests.filter(
    (d) => filter === "all" || d.platform === filter,
  );

  const summarizeCmd =
    genPlatform === "all" ? `/summarize ${hours}` : `/summarize ${hours} ${genPlatform}`;

  async function handleCopyCommand() {
    try {
      await navigator.clipboard.writeText(summarizeCmd);
      notify({
        title: `Copied ${summarizeCmd}`,
        description: `Send this command inside @${data.escalation_bot.bot_handle} on Telegram.`,
        variant: "success",
      });
    } catch {
      notify({
        title: summarizeCmd,
        description: `Run this command inside @${data.escalation_bot.bot_handle} on Telegram.`,
        variant: "info",
      });
    }
  }

  async function handleCopyDigest(digest: GroupDigestItem) {
    const lines = [
      `${digest.group_name} (${platformLabel(digest.platform)})`,
      `Scanned ${digest.messages_scanned} · Filtered ${digest.noise_filtered}`,
      "",
      ...digest.bullets.map(
        (b, idx) => `${idx + 1}. ${b.text} [${b.source_tag}] (${b.participants.join(", ")})`,
      ),
    ].join("\n");
    try {
      await navigator.clipboard.writeText(lines);
      notify({ title: "Digest copied to clipboard", variant: "success" });
    } catch {
      notify({
        title: "Clipboard blocked",
        description: "Copy bullets directly from the card.",
        variant: "warning",
      });
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
            Group Summaries
          </p>
          <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
            Group Chat Digests
          </h1>
          <p className="mt-1 text-[14px] text-ink-muted">
            Distill busy Telegram and WhatsApp groups into clear cited action bullets — on demand via <code className="font-mono text-[12px]">/summarize</code> or daily at {dailyTime}.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Filter className="h-4 w-4 text-ink-subtle" />
          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value as Platform | "all")}
            aria-label="Filter digests by platform"
            className="h-9 rounded-xl border border-line-strong bg-surface px-3 text-[12.5px] focus:border-accent"
          >
            <option value="all">All platforms</option>
            {ACTIVE_PLATFORMS.map((p) => (
              <option key={p} value={p}>
                {platformLabel(p)}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* On-demand Summarizer + Daily Delivery Controls */}
      <div className="grid gap-4 lg:grid-cols-[1.2fr_0.8fr]">
        <section className="rounded-2xl border border-line bg-surface p-5 space-y-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-accent" />
              <h2 className="font-display text-[17px] font-semibold text-ink">
                On-demand summary trigger
              </h2>
            </div>
            <Badge tone={USE_MOCKS ? "brass" : "sage"} className="font-mono text-[10.5px]">
              {summarizeCmd}
            </Badge>
          </div>

          <div className="grid gap-2.5 sm:grid-cols-[1fr_140px_130px]">
            <input
              value={groupTitle}
              onChange={(e) => setGroupTitle(e.target.value)}
              dir="auto"
              placeholder="Optional group label (e.g. Commandes Alger)"
              className="h-9 rounded-xl border border-line-strong bg-paper px-3 text-[13px] focus:border-accent"
            />
            <select
              value={genPlatform}
              onChange={(e) => setGenPlatform(e.target.value as Platform | "all")}
              aria-label="Summary target platform"
              className="h-9 rounded-xl border border-line-strong bg-paper px-3 text-[12.5px]"
            >
              <option value="telegram">Telegram</option>
              <option value="whatsapp">WhatsApp</option>
              <option value="all">All groups</option>
            </select>
            <select
              value={hours}
              onChange={(e) => setHours(Number(e.target.value))}
              aria-label="Lookback window hours"
              className="h-9 rounded-xl border border-line-strong bg-paper px-3 font-mono text-[12.5px]"
            >
              {[12, 24, 48, 72].map((h) => (
                <option key={h} value={h}>
                  Last {h}h
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className="text-[12px] text-ink-muted">
              {USE_MOCKS
                ? "Generates a simulated cited bullet digest with noise filtering."
                : `Run "${summarizeCmd}" in @${data.escalation_bot.bot_handle} on Telegram for instant delivery.`}
            </span>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" onClick={() => void handleCopyCommand()}>
                <Copy className="h-3.5 w-3.5" />
                Copy /summarize
              </Button>
              {USE_MOCKS && (
                <Button
                  size="sm"
                  onClick={() => {
                    generateDemoDigest(hours, genPlatform, groupTitle);
                    setGroupTitle("");
                    notify({
                      title: "Group digest generated",
                      description: `Added ${hours}h summary card below.`,
                      variant: "success",
                    });
                  }}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Generate preview
                </Button>
              )}
            </div>
          </div>
        </section>

        <section className="rounded-2xl border border-line bg-surface p-5 flex flex-col justify-between gap-4">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <Clock className="h-4 w-4 text-sage" />
                <h2 className="font-display text-[17px] font-semibold text-ink">
                  Daily Telegram digest
                </h2>
              </div>
              <p className="mt-1 text-[12.5px] text-ink-muted">
                Delivered automatically to your linked Escalation Bot (@{data.escalation_bot.bot_handle}).
              </p>
            </div>
            <Switch
              checked={dailyEnabled}
              disabled={!USE_MOCKS}
              onCheckedChange={(checked) => {
                toggleDailyDigest(checked);
                notify({
                  title: checked ? "Daily digest enabled" : "Daily digest paused",
                  variant: checked ? "success" : "info",
                });
              }}
              aria-label="Toggle automated daily group digest"
            />
          </div>

          <div className="flex items-center justify-between gap-3 border-t border-line pt-3 text-[12.5px]">
            <label htmlFor="daily-digest-time" className="text-ink-muted">
              Delivery window (UTC+1)
            </label>
            <select
              id="daily-digest-time"
              value={dailyTime}
              disabled={!USE_MOCKS || !dailyEnabled}
              onChange={(e) => toggleDailyDigest(dailyEnabled, e.target.value)}
              className="h-8 rounded-lg border border-line-strong bg-paper px-2.5 font-mono text-[12px]"
            >
              {["18:00", "20:00", "22:00", "08:00"].map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </div>
        </section>
      </div>

      {items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line-strong bg-surface px-6 py-12 text-center space-y-2">
          <FileText className="mx-auto h-6 w-6 text-ink-subtle mb-2" />
          <p className="text-[14px] font-medium text-ink">No digests for this platform yet</p>
          {!USE_MOCKS && (
            <p className="mx-auto max-w-md text-[12.5px] text-ink-muted">
              Send <code className="font-mono">/summarize 24</code> inside your linked Telegram bot (@{data.escalation_bot.bot_handle}) to receive a live group digest directly in Telegram.
            </p>
          )}
        </div>
      ) : (
        <div className="grid gap-5 lg:grid-cols-2">
          {items.map((digest) => {
            const pct = Math.round(
              (digest.noise_filtered / Math.max(1, digest.messages_scanned)) * 100,
            );
            return (
              <article
                key={digest.id}
                className="flex flex-col rounded-2xl border border-line bg-surface p-5 space-y-4"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <span
                      className={cn(
                        "inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl",
                        platformTint(digest.platform),
                      )}
                    >
                      <PlatformIcon platform={digest.platform} />
                    </span>
                    <div className="min-w-0">
                      <h2 dir="auto" className="truncate text-[16px] font-semibold text-ink">
                        {digest.group_name}
                      </h2>
                      <p className="font-mono text-[11px] text-ink-subtle">
                        {formatRelativeTime(digest.generated_at)}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <Badge tone="sage" className="font-mono">
                      {pct}% noise filtered
                    </Badge>
                    <button
                      type="button"
                      onClick={() => void handleCopyDigest(digest)}
                      className="rounded-lg p-1.5 text-ink-subtle hover:bg-surface-2 hover:text-ink cursor-pointer"
                      aria-label="Copy digest bullets"
                    >
                      <Copy className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2 rounded-xl border border-line bg-paper p-3 font-mono text-[11.5px]">
                  <div>
                    <span className="text-ink-subtle block">Scanned</span>
                    <strong className="text-ink text-[14px]">
                      {digest.messages_scanned} msgs
                    </strong>
                  </div>
                  <div>
                    <span className="text-ink-subtle block">Filtered out</span>
                    <strong className="text-sage text-[14px]">
                      {digest.noise_filtered} msgs
                    </strong>
                  </div>
                </div>

                <ul className="space-y-3">
                  {digest.bullets.map((b, i) => (
                    <li
                      key={i}
                      className="rounded-xl border border-line bg-paper/75 p-3.5 space-y-2"
                    >
                      <p dir="auto" className="text-[13.5px] leading-relaxed text-ink">
                        <span className="mr-2 font-mono text-[11px] font-semibold text-accent">
                          0{i + 1}
                        </span>
                        {b.text}
                      </p>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-subtle">
                        <span className="font-mono">{b.source_tag}</span>
                        <span dir="auto" className="inline-flex items-center gap-1">
                          <Users className="h-3 w-3" />
                          {b.participants.join(", ")}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
