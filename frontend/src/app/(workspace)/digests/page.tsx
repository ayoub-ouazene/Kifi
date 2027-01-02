"use client";

import { useState } from "react";
import { FileText, Filter, Users } from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { ACTIVE_PLATFORMS } from "@/lib/api/client";
import type { Platform } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, formatRelativeTime, platformLabel } from "@/lib/utils";

export default function DigestsPage() {
  const { data } = useWorkspace();
  const [filter, setFilter] = useState<Platform | "all">("all");

  const items = data.digests.filter(
    (d) => filter === "all" || d.platform === filter,
  );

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
            Distill busy Telegram and WhatsApp groups into clear cited action bullets.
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

      {items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line-strong bg-surface px-6 py-12 text-center">
          <FileText className="mx-auto h-6 w-6 text-ink-subtle mb-2" />
          <p className="text-[14px] font-medium text-ink">No digests for this platform yet</p>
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
                  <Badge tone="sage" className="font-mono">
                    {pct}% noise filtered
                  </Badge>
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
