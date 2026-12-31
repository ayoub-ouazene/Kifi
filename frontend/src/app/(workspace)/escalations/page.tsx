"use client";

import { useState } from "react";
import {
  CheckCircle2,
  Edit3,
  Hand,
  PauseCircle,
  PlayCircle,
  ShieldAlert,
} from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/providers";
import { useWorkspace } from "@/lib/store";
import {
  cn,
  formatRelativeTime,
  platformLabel,
  utf8ByteLength,
} from "@/lib/utils";

export default function EscalationsPage() {
  const { data, resolveEscalation, decideEscalationAutoReply } = useWorkspace();
  const { notify } = useToast();

  const [editingId, setEditingId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});

  function startEdit(id: string, seed: string | null) {
    setEditingId(id);
    setDrafts((prev) => ({ ...prev, [id]: prev[id] ?? seed ?? "" }));
  }

  return (
    <div className="space-y-6">
      <div>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
          Human-in-the-Loop Safety Queue
        </p>
        <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
          Escalations
        </h1>
        <p className="mt-1 text-[14px] text-ink-muted">
          Mirrors the one-time Telegram Escalation Bot state machine (<code className="font-mono text-[12px]">pending → resolved</code>). Once handled, actions lock permanently to prevent duplicate sends.
        </p>
      </div>

      <div className="space-y-4">
        {data.escalations.map((esc) => {
          const isEditing = editingId === esc.id && esc.status !== "resolved";
          const draftText = drafts[esc.id] ?? "";
          const igBytes = utf8ByteLength(draftText);

          return (
            <section
              key={esc.id}
              className={cn(
                "rounded-2xl border p-5 space-y-4",
                esc.status === "resolved"
                  ? "border-line bg-surface/65"
                  : "border-line-strong bg-surface",
              )}
            >
              {/* Header */}
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  <span
                    className={cn(
                      "inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl",
                      platformTint(esc.platform),
                    )}
                  >
                    <PlatformIcon platform={esc.platform} />
                  </span>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-[16px] font-semibold text-ink">
                        {esc.contact_name}
                      </h2>
                      <span className="font-mono text-[11px] text-ink-subtle">
                        {platformLabel(esc.platform)} · {formatRelativeTime(esc.created_at)}
                      </span>
                    </div>
                    <p className="font-mono text-[11px] text-ink-subtle truncate">
                      {esc.id}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <Badge tone={esc.confidence < 0.4 ? "crimson" : "brass"} className="font-mono">
                    conf {Math.round(esc.confidence * 100)}%
                  </Badge>
                  <Badge
                    tone={esc.status === "resolved" ? "sage" : "accent"}
                  >
                    {esc.status}
                  </Badge>
                </div>
              </div>

              {/* Reason & incoming burst */}
              <div className="rounded-xl border border-[#e7bec2]/70 bg-crimson-soft/45 px-3.5 py-2.5 text-[13px] text-ink flex items-start gap-2">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-crimson" />
                <span>{esc.reason}</span>
              </div>

              <div className="space-y-1.5">
                <p className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
                  Incoming messages
                </p>
                <div className="flex flex-col gap-1.5">
                  {esc.incoming_messages.map((msg, i) => (
                    <p
                      key={i}
                      dir="auto"
                      className="w-fit max-w-[90%] rounded-2xl rounded-bl-sm border border-line bg-paper px-3.5 py-2 text-[13.5px] text-ink"
                    >
                      {msg}
                    </p>
                  ))}
                </div>
              </div>

              {/* Suggested draft (nullable — hide Approve if null) */}
              {esc.suggested_draft ? (
                <div className="rounded-xl border border-line bg-paper p-3.5">
                  <p className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle mb-1">
                    Optional suggested_draft
                  </p>
                  <p dir="auto" className="text-[13.5px] text-ink">
                    {esc.suggested_draft}
                  </p>
                </div>
              ) : (
                <p className="text-[12px] font-mono text-ink-subtle">
                  No suggested_draft provided — Approve is hidden so you write or take over safely.
                </p>
              )}

              {/* Edit textarea */}
              {isEditing && (
                <div className="space-y-2 rounded-xl border border-line-strong bg-paper p-3.5">
                  <div className="flex items-center justify-between text-[12px]">
                    <label htmlFor={`edit-${esc.id}`} className="font-medium text-ink">
                      Custom reply (Arabizi, Arabic, French, or English)
                    </label>
                    {esc.platform === "instagram" && (
                      <span
                        className={cn(
                          "font-mono text-[11px]",
                          igBytes > 1000 ? "text-crimson font-semibold" : "text-ink-subtle",
                        )}
                      >
                        {igBytes} / 1,000 UTF-8 bytes
                      </span>
                    )}
                  </div>
                  <textarea
                    id={`edit-${esc.id}`}
                    rows={3}
                    value={draftText}
                    onChange={(e) =>
                      setDrafts((prev) => ({ ...prev, [esc.id]: e.target.value }))
                    }
                    dir="auto"
                    placeholder="Write your reply..."
                    className="w-full rounded-xl border border-line-strong bg-surface px-3 py-2 text-[13.5px] focus:border-accent"
                  />
                  <div className="flex justify-end gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setEditingId(null)}
                    >
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      disabled={!draftText.trim()}
                      onClick={() => {
                        resolveEscalation(esc.id, "edit", draftText.trim());
                        setEditingId(null);
                        notify({
                          title: "Custom reply sent",
                          description: `Delivered to ${esc.contact_name} on ${platformLabel(esc.platform)}. Buttons locked.`,
                          variant: "success",
                        });
                      }}
                    >
                      Send custom reply
                    </Button>
                  </div>
                </div>
              )}

              {/* Action buttons OR resolved summary + post-action prompt */}
              {esc.status !== "resolved" ? (
                <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3.5">
                  {esc.suggested_draft && (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => {
                        resolveEscalation(esc.id, "approve");
                        setEditingId(null);
                        notify({
                          title: "Draft approved & sent",
                          description: `Choose below whether to keep auto-reply active for ${esc.contact_name}.`,
                          variant: "success",
                        });
                      }}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Approve Draft
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => startEdit(esc.id, esc.suggested_draft)}
                  >
                    <Edit3 className="h-3.5 w-3.5" />
                    Edit Reply
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => {
                      resolveEscalation(esc.id, "take_over");
                      setEditingId(null);
                      notify({
                        title: `Taken over — ${esc.contact_name} paused`,
                        description: `Auto-reply set to paused_manual on ${platformLabel(esc.platform)}.`,
                        variant: "warning",
                      });
                    }}
                  >
                    <Hand className="h-3.5 w-3.5" />
                    Take Over
                  </Button>
                </div>
              ) : (
                <div className="space-y-3 border-t border-line pt-3.5">
                  <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink-muted">
                    <CheckCircle2 className="h-4 w-4 text-sage" />
                    <span>
                      Resolved via{" "}
                      <strong className="text-ink">{esc.resolved_action}</strong>
                      {esc.custom_reply_text ? ` — "${esc.custom_reply_text}"` : ""}
                    </span>
                  </div>

                  {/* One-time post-action auto-reply decision (for approve / edit only) */}
                  {esc.resolved_action !== "take_over" && !esc.auto_reply_decided && (
                    <div className="flex flex-col gap-3 rounded-xl border border-[#e4cfa1] bg-brass-soft/80 p-3.5 sm:flex-row sm:items-center sm:justify-between">
                      <p className="text-[13px] text-ink">
                        Reply sent to <strong>{esc.contact_name}</strong>. Keep auto-reply active for future messages on {platformLabel(esc.platform)}?
                      </p>
                      <div className="flex shrink-0 flex-wrap gap-2">
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            decideEscalationAutoReply(esc.id, true);
                            notify({
                              title: "Auto-reply kept active",
                              description: `${esc.contact_name} remains active on ${platformLabel(esc.platform)}.`,
                              variant: "success",
                            });
                          }}
                        >
                          <PlayCircle className="h-3.5 w-3.5 text-sage" />
                          Continue Auto-Reply
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => {
                            decideEscalationAutoReply(esc.id, false);
                            notify({
                              title: `Auto-reply paused for ${esc.contact_name}`,
                              description: "Saved as paused_manual. Re-enable anytime in Auto-Reply Controls.",
                              variant: "warning",
                            });
                          }}
                        >
                          <PauseCircle className="h-3.5 w-3.5" />
                          Stop Auto-Reply
                        </Button>
                      </div>
                    </div>
                  )}

                  {esc.auto_reply_decided && (
                    <p className="text-[12px] font-mono text-ink-subtle">
                      Follow-up locked: auto_reply_keep = {String(esc.auto_reply_keep)}
                    </p>
                  )}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
