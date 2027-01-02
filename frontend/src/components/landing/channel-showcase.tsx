"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, Check, Info } from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { ONBOARDING_SPECS } from "@/lib/api/onboarding";
import type { Platform } from "@/lib/api/types";
import { cn, platformLabel } from "@/lib/utils";

const CHANNEL_ORDER: Platform[] = [
  "telegram",
  "instagram",
  "messenger",
  "whatsapp",
];

export function ChannelShowcase() {
  const [selected, setSelected] = useState<Platform>("telegram");
  const spec =
    ONBOARDING_SPECS.find(
      (s) =>
        s.platform === selected &&
        (selected !== "telegram" || s.mode === "business_bot"),
    ) ?? ONBOARDING_SPECS[0]!;

  return (
    <div className="rounded-3xl border border-line bg-surface p-5 sm:p-7">
      {/* Shared-layout platform tabs */}
      <div
        role="tablist"
        aria-label="Supported social channels"
        className="grid grid-cols-2 gap-2 sm:grid-cols-4"
      >
        {CHANNEL_ORDER.map((platform) => {
          const active = selected === platform;
          return (
            <button
              key={platform}
              role="tab"
              type="button"
              aria-selected={active}
              onClick={() => setSelected(platform)}
              className={cn(
                "relative flex items-center justify-center gap-2 rounded-xl border px-3.5 py-3 text-[13.5px] font-medium transition-colors cursor-pointer",
                active
                  ? "border-transparent text-obsidian-ink"
                  : "border-line bg-paper text-ink-muted hover:text-ink",
              )}
            >
              {active && (
                <motion.span
                  layoutId="landing-channel-tab"
                  transition={{ type: "spring", stiffness: 360, damping: 30 }}
                  className="absolute inset-0 rounded-xl bg-ink"
                />
              )}
              <span className="relative z-10 inline-flex items-center gap-2">
                <PlatformIcon platform={platform} className="h-4 w-4" />
                {platformLabel(platform)}
              </span>
            </button>
          );
        })}
      </div>

      {/* Selected channel details */}
      <AnimatePresence mode="wait">
        <motion.div
          key={spec.platform}
          role="tabpanel"
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          className="mt-6 grid gap-6 lg:grid-cols-[1.15fr_0.85fr]"
        >
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                className={cn(
                  "flex h-9 w-9 items-center justify-center rounded-xl",
                  platformTint(spec.platform),
                )}
              >
                <PlatformIcon platform={spec.platform} className="h-4 w-4" />
              </span>
              <h3 className="font-display text-[22px] font-semibold tracking-[-0.02em] text-ink">
                {spec.display_name}
              </h3>
              {spec.availability === "deferred_preview" ? (
                <Badge tone="brass">Development preview</Badge>
              ) : (
                spec.recommended && <Badge tone="sage">Active now · Recommended</Badge>
              )}
            </div>

            <div className="mt-4 rounded-2xl border border-line bg-paper p-4">
              <p className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-subtle">
                Account requirement
              </p>
              <p className="mt-1.5 text-[14px] leading-relaxed text-ink">
                {spec.account_requirement}
              </p>
            </div>

            <ol className="mt-5 space-y-2.5">
              {spec.setup_steps.map((step, i) => (
                <li
                  key={step}
                  className="flex items-start gap-3 text-[13.5px] leading-relaxed text-ink-muted"
                >
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-2 font-mono text-[11px] font-semibold text-ink">
                    {i + 1}
                  </span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>
          </div>

          <div className="flex flex-col justify-between gap-4 rounded-2xl border border-line bg-surface-2 p-5">
            <div>
              <p className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-subtle">
                <AlertCircle className="h-3.5 w-3.5 text-brass" />
                Honest platform limits
              </p>
              <ul className="mt-3.5 space-y-2.5">
                {spec.known_limits.map((limit) => (
                  <li
                    key={limit}
                    className="flex items-start gap-2.5 text-[13px] leading-relaxed text-ink"
                  >
                    <Check className="mt-1 h-3.5 w-3.5 shrink-0 text-accent" />
                    <span>{limit}</span>
                  </li>
                ))}
              </ul>
            </div>

            {spec.note_for_launch && (
              <div className="flex items-start gap-2 rounded-xl border border-line-strong bg-surface p-3 text-[12px] leading-relaxed text-ink-muted">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" />
                <span>{spec.note_for_launch}</span>
              </div>
            )}
          </div>
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
