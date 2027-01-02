"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ExternalLink,
  ShieldAlert,
} from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { useToast } from "@/components/providers";
import { USE_MOCKS } from "@/lib/api/client";
import { ONBOARDING_SPECS } from "@/lib/api/onboarding";
import type { ChannelConnection, PlatformOnboardingSpec } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, platformLabel, utf8ByteLength } from "@/lib/utils";

export default function ChannelsPage() {
  const { data, toggleEscalationBotLinked, completeChannelAction } =
    useWorkspace();
  const { notify } = useToast();

  const [activeSpec, setActiveSpec] = useState<PlatformOnboardingSpec | null>(null);
  const [mtprotoOpen, setMtprotoOpen] = useState(false);
  const [igTestText, setIgTestText] = useState(
    "Salam khoya! Kayen livraison l'Alger, Oran, w Constantine b 600 DZD.",
  );

  const mtprotoSpec = ONBOARDING_SPECS.find((s) => s.mode === "mtproto")!;
  const waChannel = data.channels.find((c) => c.platform === "whatsapp");
  const waUsed = waChannel?.monthly_service_messages ?? 812;
  const waPct = Math.min(100, Math.round((waUsed / 1000) * 100));
  const igBytes = utf8ByteLength(igTestText);

  function openSpecFor(ch: ChannelConnection) {
    const spec = ONBOARDING_SPECS.find(
      (s) => s.platform === ch.platform && s.mode === ch.mode,
    );
    if (spec) setActiveSpec(spec);
  }

  return (
    <div className="space-y-6">
      <div>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
          Omnichannel Connections
        </p>
        <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
          Channels & Onboarding
        </h1>
        <p className="mt-1 text-[14px] text-ink-muted">
          Exact setup steps, account requirements, and platform limits before you connect each messaging channel.
        </p>
      </div>

      {/* Escalation Bot linking card (strictly separate from Auto-Reply Bot!) */}
      <section className="flex flex-col gap-4 rounded-2xl border border-line-strong bg-obsidian text-obsidian-ink p-5 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3.5">
          <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#20332b] text-[#7ad4b1]">
            <Bot className="h-5 w-5" />
          </span>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-display text-[18px] font-semibold">
                Kifi Escalation & Control Bot
              </h2>
              <Badge tone={data.escalation_bot.linked ? "sage" : "brass"}>
                {data.escalation_bot.linked ? "Linked" : "Not linked"}
              </Badge>
            </div>
            <p className="mt-1 text-[13px] leading-relaxed text-[#b2bfb7] max-w-2xl">
              Separate bot (<code className="font-mono text-[#e88b69]">@{data.escalation_bot.bot_handle}</code>) strictly for owner alerts (<code className="font-mono">Approve</code>, <code className="font-mono">Edit Reply</code>, <code className="font-mono">Take Over</code>) and <code className="font-mono">/pause_all</code> commands. Never replies to your customers.
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant={data.escalation_bot.linked ? "secondary" : "primary"}
          size="sm"
          disabled={!USE_MOCKS}
          onClick={() => {
            toggleEscalationBotLinked();
            notify({
              title: data.escalation_bot.linked
                ? "Escalation bot unlinked (demo)"
                : "Escalation bot linked via /start token",
              variant: data.escalation_bot.linked ? "warning" : "success",
            });
          }}
          className="shrink-0"
        >
          {USE_MOCKS
            ? data.escalation_bot.linked
              ? "Unlink (demo)"
              : "Open /start link"
            : "Live link coming soon"}
          <ExternalLink className="h-3.5 w-3.5" />
        </Button>
      </section>

      {/* Primary 4 Channel Cards (or Setup Specs in Live Mode before connected) */}
      {data.channels.length === 0 ? (
        <div className="grid gap-4 lg:grid-cols-2">
          {ONBOARDING_SPECS.filter((s) => s.mode !== "mtproto").map((spec) => (
            <section
              key={`${spec.platform}-${spec.mode}`}
              className="flex flex-col justify-between rounded-2xl border border-line bg-surface p-5 space-y-4"
            >
              <div className="space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <span
                      className={cn(
                        "inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl",
                        platformTint(spec.platform),
                      )}
                    >
                      <PlatformIcon platform={spec.platform} className="h-5 w-5" />
                    </span>
                    <div className="min-w-0">
                      <p className="text-[15.5px] font-semibold text-ink">
                        {platformLabel(spec.platform)}
                      </p>
                      <p className="text-[12px] text-ink-subtle">
                        {spec.recommended ? "Recommended channel mode" : "Optional channel mode"}
                      </p>
                    </div>
                  </div>
                  <Badge tone="neutral">Ready to connect</Badge>
                </div>
                <p className="text-[13px] leading-relaxed text-ink-muted">
                  {spec.account_requirement}
                </p>
              </div>
              <div className="flex items-center justify-between gap-2 border-t border-line pt-3.5">
                <span className="text-[12px] text-ink-subtle">
                  Channel webhooks activate on server deployment
                </span>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => setActiveSpec(spec)}
                >
                  Setup guide &amp; limits
                </Button>
              </div>
            </section>
          ))}
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {data.channels.map((ch) => {
            return (
              <section
                key={ch.id}
                className="flex flex-col justify-between rounded-2xl border border-line bg-surface p-5 space-y-4"
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <span
                        className={cn(
                          "inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl",
                          platformTint(ch.platform),
                        )}
                      >
                        <PlatformIcon platform={ch.platform} className="h-5 w-5" />
                      </span>
                      <div className="min-w-0">
                        <p className="text-[15.5px] font-semibold text-ink">
                          {platformLabel(ch.platform)}
                        </p>
                        <p dir="auto" className="truncate font-mono text-[11.5px] text-ink-subtle">
                          {ch.account_label}
                        </p>
                      </div>
                    </div>
                    <StatusPill status={ch.status} />
                  </div>

                  <p className="text-[13px] leading-relaxed text-ink-muted">
                    {ch.status_detail}
                  </p>

                  {/* Instagram mandatory mobile toggle callout */}
                  {ch.platform === "instagram" && (
                    <div className="rounded-xl border border-[#e9c5b6] bg-accent-soft/75 p-3.5 space-y-2.5">
                      <div className="flex items-start gap-2 text-[12.5px] text-ink">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                        <p>
                          <strong>Mandatory mobile toggle:</strong> Instagram App → Settings → Messages and story replies → Message controls → Connected tools → <strong>Allow access to messages = ON</strong>.
                        </p>
                      </div>
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-[11.5px] font-mono text-ink-muted">
                          <span>Message length check (1,000-byte limit)</span>
                          <span className={igBytes > 1000 ? "text-crimson font-semibold" : "text-sage"}>
                            {igBytes} / 1,000 bytes
                          </span>
                        </div>
                        <input
                          value={igTestText}
                          onChange={(e) => setIgTestText(e.target.value)}
                          dir="auto"
                          aria-label="Instagram UTF-8 byte counter input"
                          className="h-8 w-full rounded-lg border border-line-strong bg-surface px-2.5 text-[12px]"
                        />
                      </div>
                    </div>
                  )}

                  {/* WhatsApp Oct 2026 free message meter */}
                  {ch.platform === "whatsapp" && (
                    <div className="rounded-xl border border-[#e4cfa1] bg-brass-soft/70 p-3.5 space-y-2">
                      <div className="flex items-center justify-between text-[12px] font-medium text-ink">
                        <span>Free monthly service messages</span>
                        <span className="font-mono">{waUsed} / 1,000</span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full bg-surface">
                        <div
                          className={cn(
                            "h-full transition-all",
                            waPct >= 80 ? "bg-brass" : "bg-sage",
                          )}
                          style={{ width: `${waPct}%` }}
                        />
                      </div>
                      <p className="text-[11.5px] text-ink-muted">
                        Attach a payment card in Meta Billing Hub before hitting 1,000 messages. Supports WhatsApp Business App Coexistence and business-scoped IDs.
                      </p>
                    </div>
                  )}

                  {/* Telegram Secretary Mode details */}
                  {ch.platform === "telegram" && (
                    <div className="rounded-xl border border-[#bddacd] bg-sage-soft/65 p-3 text-[12.5px] text-ink">
                      <strong>No Telegram Premium required.</strong> Uses Secretary Mode (<code className="font-mono text-[11.5px]">Settings → Chat Automation</code>) with <strong>Reply to Messages</strong> only. Private 1:1 chats only · 1 bot per account · 24h window.
                    </div>
                  )}

                  {/* Messenger Page rule */}
                  {ch.platform === "messenger" && (
                    <div className="rounded-xl border border-line bg-paper p-3 text-[12.5px] text-ink-muted">
                      <strong>Facebook Pages only</strong> (Admin or messaging access required). Personal profiles, Professional Mode profiles, and Groups cannot connect.
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3.5">
                  <span className="font-mono text-[11px] text-ink-subtle truncate max-w-[200px]">
                    Account #{ch.external_id}
                  </span>
                  <div className="flex items-center gap-2">
                    {ch.status === "action_required" && (
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => {
                          completeChannelAction(ch.id);
                          notify({
                            title: `${platformLabel(ch.platform)} marked connected`,
                            description: "Mobile toggle confirmation recorded (demo mode).",
                            variant: "success",
                          });
                        }}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Confirm ready
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => openSpecFor(ch)}
                    >
                      Setup guide &amp; limits
                    </Button>
                  </div>
                </div>
              </section>
            );
          })}
        </div>
      )}

      {/* Collapsed Advanced / Optional MTProto Panel */}
      <section className="rounded-2xl border border-line bg-surface overflow-hidden">
        <button
          type="button"
          aria-expanded={mtprotoOpen}
          onClick={() => setMtprotoOpen((v) => !v)}
          className="flex w-full items-center justify-between gap-4 px-5 py-4 text-left hover:bg-surface-2/40 transition-colors cursor-pointer"
        >
          <div className="flex items-center gap-3">
            <ShieldAlert className="h-4 w-4 text-brass shrink-0" />
            <div>
              <p className="text-[14px] font-semibold text-ink">
                Advanced / Optional: Telegram MTProto (Telethon)
              </p>
              <p className="text-[12px] text-ink-muted">
                Not recommended for live replies — kept optional for historical chat import.
              </p>
            </div>
          </div>
          <ChevronDown
            className={cn(
              "h-4 w-4 text-ink-subtle transition-transform",
              mtprotoOpen && "rotate-180",
            )}
          />
        </button>

        {mtprotoOpen && (
          <div className="border-t border-line bg-paper p-5 space-y-3 text-[13px]">
            <div className="rounded-xl border border-[#e7bec2] bg-crimson-soft p-3.5 text-crimson">
              <strong>Security & ban-risk notice:</strong> MTProto grants full personal session access (stored encrypted in PostgreSQL) and carries higher rate-limit/ban risk than Secretary Mode. Telegram&apos;s official <strong>777000</strong> security alert is expected during login.
            </div>
            <p className="text-ink-muted">
              <strong>Account requirement:</strong> {mtprotoSpec.account_requirement}
            </p>
            <ul className="list-disc pl-5 text-ink-muted space-y-1">
              {mtprotoSpec.known_limits.map((lim) => (
                <li key={lim}>{lim}</li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {/* Onboarding Spec Modal */}
      <Dialog
        open={activeSpec !== null}
        onOpenChange={(open) => {
          if (!open) setActiveSpec(null);
        }}
      >
        {activeSpec && (
          <DialogContent
            title={activeSpec.display_name}
            description={activeSpec.account_requirement}
          >
            <div className="space-y-5 text-[13.5px]">
              <div>
                <h3 className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-subtle mb-2">
                  Setup steps
                </h3>
                <ol className="space-y-2">
                  {activeSpec.setup_steps.map((step, i) => (
                    <li
                      key={step}
                      className="flex items-start gap-2.5 rounded-xl border border-line bg-paper p-3"
                    >
                      <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-ink text-[10.5px] font-mono text-paper">
                        {i + 1}
                      </span>
                      <span className="text-ink leading-relaxed">{step}</span>
                    </li>
                  ))}
                </ol>
              </div>

              <div>
                <h3 className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-subtle mb-2">
                  Known limits
                </h3>
                <ul className="list-disc pl-5 space-y-1.5 text-ink-muted">
                  {activeSpec.known_limits.map((lim) => (
                    <li key={lim}>{lim}</li>
                  ))}
                </ul>
              </div>

              {activeSpec.note_for_launch && (
                <div className="rounded-xl border border-[#e4cfa1] bg-brass-soft/80 p-3 text-[12.5px] text-ink">
                  <strong>Launch note:</strong> {activeSpec.note_for_launch}
                </div>
              )}

              <div className="flex justify-end gap-2 border-t border-line pt-4">
                <Button variant="secondary" onClick={() => setActiveSpec(null)}>
                  Close
                </Button>
                <Button
                  disabled={!USE_MOCKS}
                  onClick={() => {
                    notify({
                      title: `${platformLabel(activeSpec.platform)} connection simulated`,
                      description: "Channel connection flow runs in demo preview mode.",
                      variant: "info",
                    });
                    setActiveSpec(null);
                  }}
                >
                  {USE_MOCKS ? "Start connection flow" : "Live connection coming soon"}
                </Button>
              </div>
            </div>
          </DialogContent>
        )}
      </Dialog>
    </div>
  );
}

function StatusPill({ status }: { status: ChannelConnection["status"] }) {
  switch (status) {
    case "connected":
      return <Badge tone="sage">Connected</Badge>;
    case "pending_setup":
      return <Badge tone="neutral">Pending Setup</Badge>;
    case "action_required":
      return <Badge tone="accent">Action Required</Badge>;
    case "window_warning":
      return <Badge tone="brass">Window Warning</Badge>;
    default:
      return <Badge tone="crimson">Disconnected</Badge>;
  }
}
