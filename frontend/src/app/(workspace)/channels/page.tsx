"use client";

import { useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  Copy,
  ExternalLink,
  Info,
  RefreshCw,
  ShieldAlert,
  Unlink,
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
  const {
    data,
    toggleEscalationBotLinked,
    generateTelegramBotLink,
    refreshTelegramBotStatus,
    unlinkTelegramBot,
    completeChannelAction,
  } = useWorkspace();
  const { notify } = useToast();

  const [activeSpec, setActiveSpec] = useState<PlatformOnboardingSpec | null>(null);
  const [mtprotoOpen, setMtprotoOpen] = useState(false);
  const [botBusy, setBotBusy] = useState<null | "link" | "refresh" | "unlink">(null);
  const [igTestText, setIgTestText] = useState(
    "Salam khoya! Kayen livraison l'Alger, Oran, w Constantine b 600 DZD.",
  );

  const mtprotoSpec = ONBOARDING_SPECS.find((s) => s.mode === "mtproto")!;
  const waChannel = data.channels.find((c) => c.platform === "whatsapp");
  const waUsed = waChannel?.monthly_service_messages ?? 812;
  const waPct = Math.min(100, Math.round((waUsed / 1000) * 100));
  const igBytes = utf8ByteLength(igTestText);

  const businessBotHandle =
    data.escalation_bot.business_bot_handle || "kifi_reply_bot";
  const businessConnected = Boolean(data.escalation_bot.business_connected);
  const businessCanReply = Boolean(data.escalation_bot.business_can_reply);
  const extraRights = data.escalation_bot.extra_rights_warning ?? [];
  const telegramBizStatus: ChannelConnection["status"] = businessConnected
    ? businessCanReply
      ? "connected"
      : "action_required"
    : "pending_setup";

  function openSpecFor(ch: ChannelConnection) {
    const spec = ONBOARDING_SPECS.find(
      (s) => s.platform === ch.platform && s.mode === ch.mode,
    );
    if (spec) setActiveSpec(spec);
  }

  async function handleGenerateLink() {
    if (USE_MOCKS) {
      toggleEscalationBotLinked();
      notify({
        title: data.escalation_bot.linked
          ? "Escalation bot unlinked (demo)"
          : "Escalation bot linked via /start token",
        variant: data.escalation_bot.linked ? "warning" : "success",
      });
      return;
    }
    setBotBusy("link");
    try {
      const res = await generateTelegramBotLink();
      if (!res) {
        notify({
          title: "Telegram linking API unavailable",
          description:
            "The backend server has not enabled /telegram/bot-link yet.",
          variant: "warning",
        });
        return;
      }
      if (res.escalation_bot_url) {
        window.open(res.escalation_bot_url, "_blank", "noopener,noreferrer");
      }
      notify({
        title: "Telegram /start link ready",
        description:
          "Press Start inside Telegram, then click Refresh status here.",
        variant: "success",
      });
    } catch (err) {
      notify({
        title: "Could not generate Telegram link",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    } finally {
      setBotBusy(null);
    }
  }

  async function handleRefreshStatus() {
    setBotBusy("refresh");
    try {
      const status = await refreshTelegramBotStatus();
      if (!status) {
        notify({
          title: "Telegram status API unavailable",
          description: "Using profile fallback until backend update deploys.",
          variant: "warning",
        });
        return;
      }
      notify({
        title: "Telegram status synced",
        description: status.linked
          ? `Linked${status.telegram_username ? ` to @${status.telegram_username}` : ""} · Secretary Bot ${status.business_connected ? "connected" : "pending"}`
          : "Escalation Bot not linked yet — tap Start in Telegram first.",
        variant: status.linked ? "success" : "info",
      });
    } catch (err) {
      notify({
        title: "Could not refresh Telegram status",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    } finally {
      setBotBusy(null);
    }
  }

  async function handleUnlink() {
    setBotBusy("unlink");
    try {
      await unlinkTelegramBot();
      notify({
        title: "Telegram Escalation Bot unlinked",
        variant: "warning",
      });
    } catch (err) {
      notify({
        title: "Could not unlink Telegram bot",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    } finally {
      setBotBusy(null);
    }
  }

  async function copyHandle(handle: string) {
    try {
      await navigator.clipboard.writeText(`@${handle}`);
      notify({
        title: `Copied @${handle}`,
        description:
          "Paste in Telegram → Settings → Your Account → Chat Automation.",
        variant: "success",
      });
    } catch {
      notify({
        title: `@${handle}`,
        description: "Add this bot username under Telegram → Chat Automation.",
        variant: "info",
      });
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
          Omnichannel Connections
        </p>
        <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
          Channels &amp; Onboarding
        </h1>
        <p className="mt-1 text-[14px] text-ink-muted">
          Telegram auto-reply and escalation alerts are live end-to-end. Meta channels (Instagram, Messenger, WhatsApp) remain in development preview while Meta verification &amp; App Review are deferred.
        </p>
      </div>

      {/* Escalation Bot linking card (strictly separate from Auto-Reply Bot!) */}
      <section className="rounded-2xl border border-line-strong bg-obsidian text-obsidian-ink p-5 space-y-4">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-3.5">
            <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#20332b] text-[#7ad4b1]">
              <Bot className="h-5 w-5" />
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-[16px] font-semibold">
                  Kifi Escalation &amp; Control Bot
                </h2>
                {data.escalation_bot.linked ? (
                  <Badge tone="sage">
                    Linked
                    {data.escalation_bot.telegram_username
                      ? ` to @${data.escalation_bot.telegram_username}`
                      : data.escalation_bot.telegram_chat_id
                        ? ` (#${data.escalation_bot.telegram_chat_id})`
                        : ""}
                  </Badge>
                ) : (
                  <Badge tone="brass">Not linked</Badge>
                )}
              </div>
              <p className="mt-1 text-[13px] leading-relaxed text-[#b2bfb7] max-w-2xl">
                Separate bot (<code className="font-mono text-[#e88b69]">@{data.escalation_bot.bot_handle}</code>) strictly for owner alerts (<code className="font-mono">Approve</code>, <code className="font-mono">Edit Reply</code>, <code className="font-mono">Take Over</code>), <code className="font-mono">/pause_all</code> controls, and <code className="font-mono">/summarize</code> digests. Never replies to your customers.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {!USE_MOCKS && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={botBusy !== null}
                onClick={() => void handleRefreshStatus()}
              >
                <RefreshCw
                  className={cn(
                    "h-3.5 w-3.5",
                    botBusy === "refresh" && "animate-spin",
                  )}
                />
                {botBusy === "refresh" ? "Refreshing…" : "Refresh status"}
              </Button>
            )}
            <Button
              type="button"
              variant={data.escalation_bot.linked ? "secondary" : "primary"}
              size="sm"
              disabled={botBusy !== null}
              onClick={() => void handleGenerateLink()}
            >
              {USE_MOCKS
                ? data.escalation_bot.linked
                  ? "Unlink (demo)"
                  : "Open /start link"
                : botBusy === "link"
                  ? "Generating link…"
                  : data.escalation_bot.linked
                    ? "Regenerate /start link"
                    : "Connect via /start link"}
              <ExternalLink className="h-3.5 w-3.5" />
            </Button>
            {!USE_MOCKS && data.escalation_bot.linked && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={botBusy !== null}
                onClick={() => void handleUnlink()}
                className="text-[#f0b4b4] hover:bg-[#3a1f22] hover:text-white"
              >
                <Unlink className="h-3.5 w-3.5" />
                {botBusy === "unlink" ? "Unlinking…" : "Unlink"}
              </Button>
            )}
          </div>
        </div>

        {!USE_MOCKS && data.escalation_bot.link_url && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#2d443a] bg-[#15211c] px-4 py-2.5 text-[12.5px]">
            <div className="min-w-0">
              <span className="text-[#9bb0a5]">Direct Telegram link: </span>
              <a
                href={data.escalation_bot.link_url}
                target="_blank"
                rel="noopener noreferrer"
                className="font-mono text-[#7ad4b1] underline break-all"
              >
                {data.escalation_bot.link_url}
              </a>
            </div>
            <span className="text-[11.5px] text-[#9bb0a5]">
              Tap Start in Telegram, then click Refresh status.
            </span>
          </div>
        )}

        {!USE_MOCKS && data.escalation_bot.live_api_available === false && (
          <p className="text-[12px] text-[#d9be83]">
            Live bot-linking endpoints are returning 404 on this backend deployment; profile fallback status is shown.
          </p>
        )}
      </section>

      {/* Live / Setup Cards vs Mock Cards */}
      {data.channels.length === 0 ? (
        <div className="grid gap-4 lg:grid-cols-2">
          {ONBOARDING_SPECS.filter((s) => s.mode !== "mtproto").map((spec) => {
            const isTelegram = spec.platform === "telegram";
            const isDeferredMeta = spec.availability === "deferred_preview";

            return (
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
                          {spec.display_name}
                        </p>
                        <p className="text-[11.5px] font-mono text-ink-subtle truncate">
                          {isTelegram
                            ? `@${businessBotHandle} · Secretary Mode`
                            : spec.mode}
                        </p>
                      </div>
                    </div>
                    {isTelegram ? (
                      <StatusPill status={telegramBizStatus} />
                    ) : (
                      <Badge tone="brass">Meta review deferred</Badge>
                    )}
                  </div>

                  <p className="text-[13px] leading-relaxed text-ink-muted">
                    {spec.account_requirement}
                  </p>

                  {isTelegram && (
                    <div className="space-y-2.5">
                      <div className="rounded-xl border border-[#bddacd] bg-sage-soft/65 p-3 text-[12.5px] text-ink">
                        <strong>Active channel (free Telegram):</strong> Open{" "}
                        <code className="font-mono text-[11.5px]">
                          Settings → Your Account → Chat Automation
                        </code>{" "}
                        and add <code className="font-mono text-[11.5px]">@{businessBotHandle}</code>{" "}
                        with <strong>Reply to Messages</strong> enabled.
                      </div>
                      {businessConnected && !businessCanReply && (
                        <div className="flex items-start gap-2 rounded-xl border border-[#e7bec2] bg-crimson-soft p-3 text-[12.5px] text-crimson">
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                          <span>
                            Telegram connected, but <strong>Reply to Messages</strong> permission is OFF. Enable it in Chat Automation so Kifi can reply.
                          </span>
                        </div>
                      )}
                      {extraRights.length > 0 && (
                        <div className="flex items-start gap-2 rounded-xl border border-[#e4cfa1] bg-brass-soft/80 p-3 text-[12.5px] text-ink">
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-brass" />
                          <span>
                            Extra sensitive permissions enabled ({extraRights.join(", ")}). Recommended: leave only <strong>Reply to Messages</strong> ON.
                          </span>
                        </div>
                      )}
                    </div>
                  )}

                  {isDeferredMeta && (
                    <div className="flex items-start gap-2 rounded-xl border border-[#e4cfa1] bg-brass-soft/70 p-3 text-[12.5px] text-ink">
                      <Info className="mt-0.5 h-4 w-4 shrink-0 text-brass" />
                      <span>
                        Unavailable for public auto-reply right now: backend webhook &amp; adapter code is built, while Meta Business Verification, App Review, and publication remain deferred in this project.
                      </span>
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3.5">
                  <span className="font-mono text-[11px] text-ink-subtle truncate max-w-[220px]">
                    {isTelegram
                      ? data.escalation_bot.business_connection_id
                        ? `Conn #${data.escalation_bot.business_connection_id}`
                        : "Waiting for Chat Automation event"
                      : "Development preview only"}
                  </span>
                  <div className="flex items-center gap-2">
                    {isTelegram && (
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => void copyHandle(businessBotHandle)}
                      >
                        <Copy className="h-3.5 w-3.5" />
                        Copy @{businessBotHandle}
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => setActiveSpec(spec)}
                    >
                      Setup guide &amp; limits
                    </Button>
                  </div>
                </div>
              </section>
            );
          })}
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {data.channels.map((ch) => {
            const isMeta = ch.platform !== "telegram";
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
                    <div className="flex items-center gap-1.5">
                      {isMeta && <Badge tone="brass">Meta preview</Badge>}
                      <StatusPill status={ch.status} />
                    </div>
                  </div>

                  <p className="text-[13px] leading-relaxed text-ink-muted">
                    {ch.status_detail}
                  </p>

                  {isMeta && (
                    <div className="flex items-start gap-2 rounded-xl border border-[#e4cfa1] bg-brass-soft/65 p-3 text-[12px] text-ink">
                      <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brass" />
                      <span>
                        Simulated preview only — live public auto-replies on Meta platforms are deferred pending Meta Business Verification, App Review, and publication.
                      </span>
                    </div>
                  )}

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
              <strong>Security &amp; ban-risk notice:</strong> MTProto grants full personal session access (stored encrypted in PostgreSQL) and carries higher rate-limit/ban risk than Secretary Mode. Telegram&apos;s official <strong>777000</strong> security alert is expected during login.
            </div>
            <p className="text-ink-muted">
              <strong>Account requirement:</strong> {mtprotoSpec.account_requirement}
            </p>
            <ul className="list-disc pl-5 text-ink-muted space-y-1">
              {mtprotoSpec.known_limits.map((lim) => (
                <li key={lim}>{lim}</li>
              ))}
            </ul>
            <div className="pt-2">
              <Link href="/ingestion?source=mtproto">
                <Button size="sm" variant="secondary">
                  Open MTProto historical import →
                </Button>
              </Link>
            </div>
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
                  <strong>Status &amp; Launch note:</strong> {activeSpec.note_for_launch}
                </div>
              )}

              <div className="flex justify-end gap-2 border-t border-line pt-4">
                <Button variant="secondary" onClick={() => setActiveSpec(null)}>
                  Close
                </Button>
                {activeSpec.platform === "telegram" ? (
                  <Button
                    onClick={() => {
                      void copyHandle(businessBotHandle);
                      setActiveSpec(null);
                    }}
                  >
                    <Copy className="h-3.5 w-3.5" />
                    Copy @{businessBotHandle}
                  </Button>
                ) : (
                  <Button
                    disabled={!USE_MOCKS}
                    onClick={() => {
                      notify({
                        title: `${platformLabel(activeSpec.platform)} preview`,
                        description:
                          "Live Meta onboarding stays paused pending Meta verification & App Review.",
                        variant: "info",
                      });
                      setActiveSpec(null);
                    }}
                  >
                    {USE_MOCKS
                      ? "Preview setup flow"
                      : "Paused pending Meta App Review"}
                  </Button>
                )}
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
