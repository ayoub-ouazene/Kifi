"use client";

import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FileArchive,
  PauseCircle,
  PlayCircle,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/providers";
import { USE_MOCKS, resolveEffectiveStatus } from "@/lib/api/client";
import { useWorkspace } from "@/lib/store";
import { cn, formatDzd, formatRelativeTime, platformLabel } from "@/lib/utils";

export default function DashboardPage() {
  const { data, setGlobalPaused } = useWorkspace();
  const { notify } = useToast();

  const pendingEscalations = data.escalations.filter(
    (e) => e.status !== "resolved",
  );
  const effectivePausedContacts = data.overview.contacts.filter(
    (c) => !resolveEffectiveStatus(data.overview, c).allowed,
  ).length;
  const totalMessagesToday = data.channels.reduce(
    (sum, c) => sum + c.messages_today,
    0,
  );

  function toggleGlobal() {
    if (!USE_MOCKS) {
      notify({
        title: "Live controls endpoint not connected yet",
        description:
          "Global pause syncs once live channel control routes are enabled on the server.",
        variant: "info",
      });
      return;
    }
    const next = !data.overview.global_paused;
    setGlobalPaused(next);
    notify({
      title: next ? "All auto-replies paused" : "Global kill-switch released",
      description: next
        ? "Contact and platform pause states are preserved underneath."
        : "Previously paused platforms and contacts stay paused.",
      variant: next ? "warning" : "success",
    });
  }

  const firstName = data.user.name.trim().split(" ")[0];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
            Workspace Overview
          </p>
          <h1
            dir="auto"
            className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink"
          >
            {firstName ? `Salem ${firstName} — inbox health` : "Workspace overview"}
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link href="/playground">
            <Button variant="secondary" size="sm">
              <Sparkles className="h-3.5 w-3.5" />
              Test Playground
            </Button>
          </Link>
          <Link href="/ingestion">
            <Button size="sm">
              <FileArchive className="h-3.5 w-3.5" />
              Upload ZIP Chats
            </Button>
          </Link>
        </div>
      </div>

      {/* Global Kill-Switch Banner */}
      <section
        className={cn(
          "flex flex-col gap-4 rounded-2xl border p-5 sm:flex-row sm:items-center sm:justify-between",
          data.overview.global_paused
            ? "border-[#e7bec2] bg-crimson-soft"
            : "border-[#bddacd] bg-sage-soft/75",
        )}
      >
        <div className="flex items-start gap-3.5">
          {data.overview.global_paused ? (
            <PauseCircle className="mt-0.5 h-5 w-5 shrink-0 text-crimson" />
          ) : (
            <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-sage" />
          )}
          <div>
            <h2 className="text-[15px] font-semibold text-ink">
              {data.overview.global_paused
                ? "Emergency Pause is ON — zero auto-replies are being sent"
                : "Auto-reply engine is armed with 3-level guardrails"}
            </h2>
            <p className="mt-0.5 text-[13px] text-ink-muted">
              {!USE_MOCKS
                ? "Live channel controls and webhooks are not connected yet."
                : data.overview.global_paused
                  ? "Your platform and per-contact rules are safely preserved underneath."
                  : `${effectivePausedContacts} of ${data.overview.contacts.length} contacts are effectively paused right now (global → platform → contact).`}
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant={data.overview.global_paused ? "dark" : "outline"}
          size="sm"
          disabled={!USE_MOCKS}
          onClick={toggleGlobal}
          className="shrink-0 bg-surface"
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
      </section>

      {/* Summary metrics */}
      <section className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
        <MetricCard
          label="Messages today"
          value={USE_MOCKS ? String(totalMessagesToday) : "—"}
          hint={USE_MOCKS ? "Across connected channels" : "Connect channels for live volume"}
        />
        <MetricCard
          label="Pending escalations"
          value={String(pendingEscalations.length)}
          hint={pendingEscalations.length > 0 ? "Needs your review" : "Queue clear"}
          tone={pendingEscalations.length > 0 ? "accent" : "sage"}
        />
        <MetricCard
          label="Ready personas"
          value={`${data.personas.filter((p) => p.status === "ready").length} / ${data.personas.length}`}
          hint="Verified for auto-reply"
        />
        <MetricCard
          label="Wallet balance"
          value={formatDzd(data.user.g_balance)}
          hint="Prepaid DZD credits"
        />
      </section>

      {/* Channel health strip */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-display text-[19px] font-semibold tracking-[-0.02em] text-ink">
            Channel health
          </h2>
          <Link
            href="/channels"
            className="inline-flex items-center gap-1 text-[13px] font-medium text-accent hover:underline"
          >
            Manage channels
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
        {data.channels.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-line-strong bg-surface p-6 text-center space-y-2">
            <p className="text-[14px] font-medium text-ink">No social channels connected yet</p>
            <p className="text-[12.5px] text-ink-muted">
              Train a persona in Chat Ingestion first, or preview platform setup steps under Channels.
            </p>
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            {data.channels.map((ch) => {
              const paused = data.overview.platform_paused[ch.platform];
              return (
                <Link
                  key={ch.id}
                  href="/channels"
                  className="group rounded-2xl border border-line bg-surface p-4 transition-colors hover:border-line-strong"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={cn(
                        "inline-flex h-8 w-8 items-center justify-center rounded-xl",
                        platformTint(ch.platform),
                      )}
                    >
                      <PlatformIcon platform={ch.platform} />
                    </span>
                    <ChannelBadge status={ch.status} paused={paused} />
                  </div>
                  <p className="mt-3 text-[14px] font-semibold text-ink">
                    {platformLabel(ch.platform)}
                  </p>
                  <p dir="auto" className="truncate text-[12px] text-ink-muted">
                    {ch.account_label}
                  </p>
                  <p className="mt-2.5 text-[11.5px] leading-relaxed text-ink-subtle line-clamp-2">
                    {ch.status_detail}
                  </p>
                  <div className="mt-3 flex items-center justify-between border-t border-line pt-2.5 font-mono text-[11px] text-ink-subtle">
                    <span>{ch.messages_today} msgs today</span>
                    <span>{ch.last_event_at ? formatRelativeTime(ch.last_event_at) : "—"}</span>
                  </div>
                </Link>
              );
            })}
          </div>
        )}
      </section>

      {/* Two-column lower grid */}
      <div className="grid gap-6 lg:grid-cols-[1.1fr_0.9fr]">
        {/* Escalation snapshot */}
        <section className="rounded-2xl border border-line bg-surface p-5">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-accent" />
              <h2 className="font-display text-[18px] font-semibold tracking-[-0.02em] text-ink">
                Escalation queue
              </h2>
            </div>
            <Link
              href="/escalations"
              className="text-[12.5px] font-medium text-accent hover:underline"
            >
              Open queue
            </Link>
          </div>

          {pendingEscalations.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line-strong bg-paper px-4 py-8 text-center">
              <p className="text-[13.5px] font-medium text-ink">All caught up</p>
              <p className="mt-1 text-[12.5px] text-ink-muted">
                No low-confidence or sensitive messages waiting right now.
              </p>
            </div>
          ) : (
            <ul className="space-y-3">
              {pendingEscalations.map((esc) => (
                <li
                  key={esc.id}
                  className="rounded-xl border border-line bg-paper p-3.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className={cn(
                          "inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-lg",
                          platformTint(esc.platform),
                        )}
                      >
                        <PlatformIcon platform={esc.platform} className="h-3.5 w-3.5" />
                      </span>
                      <span dir="auto" className="truncate text-[13.5px] font-semibold text-ink">
                        {esc.contact_name}
                      </span>
                    </div>
                    <Badge tone="crimson" className="font-mono">
                      {Math.round(esc.confidence * 100)}%
                    </Badge>
                  </div>
                  <p
                    dir="auto"
                    className="mt-2 rounded-lg border border-line bg-surface px-3 py-2 text-[12.5px] text-ink"
                  >
                    {esc.incoming_messages[esc.incoming_messages.length - 1]}
                  </p>
                  <p className="mt-1.5 text-[12px] text-ink-muted">{esc.reason}</p>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Persona readiness */}
        <section className="rounded-2xl border border-line bg-surface p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="font-display text-[18px] font-semibold tracking-[-0.02em] text-ink">
              Persona readiness
            </h2>
            <Link
              href="/personas"
              className="text-[12.5px] font-medium text-accent hover:underline"
            >
              Manage all
            </Link>
          </div>
          {data.personas.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line-strong bg-paper px-4 py-8 text-center space-y-2.5">
              <p className="text-[13.5px] font-medium text-ink">No personas yet</p>
              <p className="text-[12.5px] text-ink-muted">
                Create your first Darija persona, add rules, and upload chat exports.
              </p>
              <Link href="/personas" className="inline-block pt-1">
                <Button size="sm">Create persona</Button>
              </Link>
            </div>
          ) : (
            <ul className="space-y-3">
              {data.personas.map((persona) => (
                <li
                  key={persona.id}
                  className="rounded-xl border border-line bg-paper p-3.5"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p dir="auto" className="truncate text-[14px] font-semibold text-ink">
                        {persona.name}
                      </p>
                      <p className="mt-0.5 text-[12px] text-ink-muted">
                        {persona.script_preference === "arabic"
                          ? "Arabic script"
                          : "Arabizi script"}{" "}
                        · {persona.indexed_examples} examples · {persona.behavioral_rules.length} rules
                      </p>
                    </div>
                    <PersonaBadge status={persona.status} />
                  </div>
                  <div className="mt-2.5 flex flex-wrap items-center gap-2">
                    <Link
                      href="/playground"
                      className="rounded-lg border border-line bg-surface px-2.5 py-1 text-[11.5px] font-medium text-ink hover:border-line-strong"
                    >
                      Test reply
                    </Link>
                    <Link
                      href="/channels"
                      className="rounded-lg border border-line bg-surface px-2.5 py-1 text-[11.5px] font-medium text-accent hover:border-accent/50"
                    >
                      Connect Agent →
                    </Link>
                  </div>
                  {persona.verification && !persona.verification.passed && (
                    <p dir="auto" className="mt-2 flex items-start gap-1.5 rounded-lg bg-brass-soft px-2.5 py-1.5 text-[11.5px] text-brass">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>{persona.verification.failures[0]}</span>
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

function MetricCard({
  label,
  value,
  hint,
  tone = "neutral",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "neutral" | "accent" | "sage";
}) {
  return (
    <div className="rounded-2xl border border-line bg-surface p-4">
      <p className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
        {label}
      </p>
      <p
        className={cn(
          "mt-2 font-display text-[26px] font-semibold tracking-[-0.03em] leading-none",
          tone === "accent" && "text-accent",
          tone === "sage" && "text-sage",
          tone === "neutral" && "text-ink",
        )}
      >
        {value}
      </p>
      <p className="mt-1.5 text-[12px] text-ink-muted">{hint}</p>
    </div>
  );
}

function ChannelBadge({
  status,
  paused,
}: {
  status: string;
  paused: boolean;
}) {
  if (paused) return <Badge tone="brass">Paused</Badge>;
  switch (status) {
    case "connected":
      return <Badge tone="sage">Connected</Badge>;
    case "action_required":
      return <Badge tone="accent">Action needed</Badge>;
    case "window_warning":
      return <Badge tone="brass">Window / billing</Badge>;
    case "pending_setup":
      return <Badge tone="neutral">Pending</Badge>;
    default:
      return <Badge tone="crimson">Disconnected</Badge>;
  }
}

function PersonaBadge({ status }: { status: string }) {
  switch (status) {
    case "ready":
      return <Badge tone="sage">Ready</Badge>;
    case "indexing":
      return <Badge tone="accent">Indexing</Badge>;
    case "failed":
      return <Badge tone="crimson">Failed</Badge>;
    default:
      return <Badge tone="brass">Pending</Badge>;
  }
}
