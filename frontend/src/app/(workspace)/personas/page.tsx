"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  CheckCircle2,
  Edit3,
  Plus,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/components/providers";
import { USE_MOCKS } from "@/lib/api/client";
import { useWorkspace } from "@/lib/store";
import type { BehavioralRuleType, DarijaScript } from "@/lib/api/types";
import { cn, formatDzd, formatRelativeTime } from "@/lib/utils";

export default function PersonasPage() {
  const {
    data,
    activePersonaId,
    setActivePersonaId,
    createPersona,
    updatePersona,
    deletePersona,
    addBehavioralRule,
    toggleBehavioralRule,
    updateBehavioralRule,
    reorderBehavioralRules,
    deleteBehavioralRule,
  } = useWorkspace();
  const { notify } = useToast();

  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newScript, setNewScript] = useState<DarijaScript>("arabizi");
  const [newLimit, setNewLimit] = useState("1500");

  const [ruleType, setRuleType] = useState<BehavioralRuleType>("negative_constraint");
  const [ruleText, setRuleText] = useState("");
  const [ruleError, setRuleError] = useState<string | null>(null);
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [editingRuleText, setEditingRuleText] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const selected =
    data.personas.find((p) => p.id === activePersonaId) ?? data.personas[0];
  const orderedRules = selected
    ? [...selected.behavioral_rules].sort((a, b) => a.priority - b.priority)
    : [];

  async function handleCreatePersona(e: FormEvent) {
    e.preventDefault();
    if (newName.trim().length < 2) {
      notify({
        title: "Persona name required",
        description: "Give your persona a clear label (e.g. Storefront Darija).",
        variant: "error",
      });
      return;
    }
    try {
      const created = await createPersona({
        name: newName,
        description: newDesc,
        script_preference: newScript,
        limit_balance: Math.max(0, Number(newLimit) || 1000),
      });
      setNewName("");
      setNewDesc("");
      setNewScript("arabizi");
      setCreateOpen(false);
      notify({
        title: "Persona created",
        description: `"${created.name}" starts in pending status until verified.`,
        variant: "success",
      });
    } catch (err) {
      notify({
        title: "Could not create persona",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleAddRule(e: FormEvent) {
    e.preventDefault();
    if (!selected) return;
    if (ruleText.trim().length < 6) {
      setRuleError("Write at least 6 characters describing the rule.");
      return;
    }
    setRuleError(null);
    try {
      await addBehavioralRule(selected.id, ruleType, ruleText);
      setRuleText("");
      notify({
        title: "Behavioral rule added",
        description:
          ruleType === "negative_constraint"
            ? "Saved to guide what Kifi must avoid."
            : "Saved as a strict reply instruction.",
        variant: "success",
      });
    } catch (err) {
      notify({
        title: "Could not add rule",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleDeletePersona(id: string, name: string) {
    try {
      await deletePersona(id);
      setConfirmDeleteId(null);
      notify({
        title: "Persona deleted",
        description: `"${name}" was removed.`,
        variant: "info",
      });
    } catch (err) {
      notify({
        title: "Could not delete persona",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleToggleRule(personaId: string, ruleId: string) {
    try {
      await toggleBehavioralRule(personaId, ruleId);
    } catch (err) {
      notify({
        title: "Could not toggle rule",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleDeleteRule(personaId: string, ruleId: string) {
    try {
      await deleteBehavioralRule(personaId, ruleId);
      notify({ title: "Rule removed", variant: "info" });
    } catch (err) {
      notify({
        title: "Could not delete rule",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleSaveRuleEdit(personaId: string, ruleId: string) {
    const cleaned = editingRuleText.trim();
    if (cleaned.length < 3) {
      notify({
        title: "Rule text too short",
        description: "Write at least 3 characters before saving.",
        variant: "warning",
      });
      return;
    }
    try {
      await updateBehavioralRule(personaId, ruleId, { content: cleaned });
      setEditingRuleId(null);
      notify({ title: "Rule updated", variant: "success" });
    } catch (err) {
      notify({
        title: "Could not update rule",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleMoveRule(
    personaId: string,
    index: number,
    direction: -1 | 1,
  ) {
    const nextIdx = index + direction;
    if (nextIdx < 0 || nextIdx >= orderedRules.length) return;
    const swapped = [...orderedRules];
    const [moved] = swapped.splice(index, 1);
    if (!moved) return;
    swapped.splice(nextIdx, 0, moved);
    try {
      await reorderBehavioralRules(
        personaId,
        swapped.map((r) => r.id),
      );
    } catch (err) {
      notify({
        title: "Could not reorder rules",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handleUpdate(
    id: string,
    patch: Parameters<typeof updatePersona>[1],
    toastTitle?: string,
    toastDesc?: string,
  ) {
    try {
      await updatePersona(id, patch);
      if (toastTitle) {
        notify({ title: toastTitle, description: toastDesc, variant: "success" });
      }
    } catch (err) {
      notify({
        title: "Update failed",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
            Voice &amp; Guardrails
          </p>
          <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
            Personas &amp; Style
          </h1>
          <p className="mt-1 text-[14px] text-ink-muted">
            Readiness status is updated automatically after indexing and verification checks pass — never changed manually.
          </p>
        </div>

        <Dialog open={createOpen} onOpenChange={setCreateOpen}>
          <DialogTrigger asChild>
            <Button size="sm">
              <Plus className="h-4 w-4" />
              New persona
            </Button>
          </DialogTrigger>
          <DialogContent
            title="Create persona"
            description="New personas start as pending until at least 10 cleaned examples are indexed in Qdrant."
          >
            <form onSubmit={(e) => void handleCreatePersona(e)} className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="persona-name" className="text-[13px] font-medium text-ink">
                  Persona name
                </label>
                <input
                  id="persona-name"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  dir="auto"
                  placeholder="e.g. Boutique El-Biar — Casual Arabizi"
                  className="h-10 w-full rounded-xl border border-line-strong bg-paper px-3 text-[14px] focus:border-accent"
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="persona-desc" className="text-[13px] font-medium text-ink">
                  Tone description
                </label>
                <textarea
                  id="persona-desc"
                  rows={3}
                  value={newDesc}
                  onChange={(e) => setNewDesc(e.target.value)}
                  dir="auto"
                  placeholder="Warm Algiers tone, short bubbles, light French mix..."
                  className="w-full rounded-xl border border-line-strong bg-paper px-3 py-2 text-[13.5px] focus:border-accent"
                />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <span className="text-[13px] font-medium text-ink">Darija script</span>
                  <div className="grid grid-cols-2 gap-2">
                    {(["arabizi", "arabic"] as const).map((script) => (
                      <button
                        key={script}
                        type="button"
                        onClick={() => setNewScript(script)}
                        className={cn(
                          "rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors cursor-pointer",
                          newScript === script
                            ? "border-ink bg-ink text-paper"
                            : "border-line-strong bg-paper text-ink-muted hover:bg-surface-2",
                        )}
                      >
                        {script === "arabizi" ? "Arabizi (3/7/9)" : "العربية (Arabic)"}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="persona-limit" className="text-[13px] font-medium text-ink">
                    Spend cap (DZD)
                  </label>
                  <input
                    id="persona-limit"
                    type="number"
                    min={0}
                    step={100}
                    value={newLimit}
                    onChange={(e) => setNewLimit(e.target.value)}
                    className="h-10 w-full rounded-xl border border-line-strong bg-paper px-3 font-mono text-[13.5px] focus:border-accent"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <Button type="button" variant="ghost" onClick={() => setCreateOpen(false)}>
                  Cancel
                </Button>
                <Button type="submit">Create persona</Button>
              </div>
            </form>
          </DialogContent>
        </Dialog>
      </div>

      {/* Main split */}
      <div className="grid gap-6 xl:grid-cols-[300px_1fr]">
        {/* Persona list */}
        <div className="space-y-2.5">
          {data.personas.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-line-strong bg-surface p-6 text-center text-[13px] text-ink-muted">
              No personas found yet. Click <strong>New persona</strong> to create one.
            </div>
          ) : (
            data.personas.map((persona) => {
              const active = persona.id === selected?.id;
              return (
                <button
                  key={persona.id}
                  type="button"
                  onClick={() => {
                    setConfirmDeleteId(null);
                    setActivePersonaId(persona.id);
                  }}
                  className={cn(
                    "w-full rounded-2xl border p-4 text-left transition-colors cursor-pointer",
                    active
                      ? "border-ink bg-surface shadow-[0_6px_24px_rgba(20,24,22,0.06)]"
                      : "border-line bg-surface/65 hover:border-line-strong",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <p dir="auto" className="min-w-0 truncate text-[14px] font-semibold text-ink">
                      {persona.name}
                    </p>
                    <Badge
                      tone={
                        persona.status === "ready"
                          ? "sage"
                          : persona.status === "indexing"
                            ? "accent"
                            : persona.status === "failed"
                              ? "crimson"
                              : "brass"
                      }
                    >
                      {persona.status}
                    </Badge>
                  </div>
                  <p className="mt-1.5 text-[12px] text-ink-muted">
                    {persona.script_preference === "arabic" ? "Arabic script" : "Arabizi"} · {persona.indexed_examples} indexed examples
                  </p>
                  <div className="mt-2.5 flex items-center justify-between text-[11.5px] font-mono text-ink-subtle">
                    <span>{formatDzd(persona.consumption)} / {formatDzd(persona.limit_balance)}</span>
                    <span>{persona.behavioral_rules.length} rules</span>
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Detail editor */}
        {selected ? (
          <div className="space-y-5">
            {/* Core info */}
            <section className="rounded-2xl border border-line bg-surface p-5 space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-1 min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 dir="auto" className="font-display text-[22px] font-semibold tracking-[-0.02em] text-ink">
                      {selected.name}
                    </h2>
                    <Badge
                      tone={
                        selected.status === "ready"
                          ? "sage"
                          : selected.status === "indexing"
                            ? "accent"
                            : selected.status === "failed"
                              ? "crimson"
                              : "brass"
                      }
                    >
                      Verification: {selected.status}
                    </Badge>
                  </div>
                  <p dir="auto" className="text-[13.5px] leading-relaxed text-ink-muted">
                    {selected.description ?? "No tone description set."}
                  </p>
                </div>

                <div className="flex items-center gap-3">
                  <div className="flex items-center gap-2 rounded-full border border-line bg-paper px-3 py-1.5">
                    <span className="text-[12px] text-ink-muted">Active</span>
                    <Switch
                      checked={selected.is_active}
                      onCheckedChange={(checked) =>
                        void handleUpdate(selected.id, { is_active: checked })
                      }
                      aria-label={`Toggle ${selected.name} active state`}
                    />
                  </div>
                  {confirmDeleteId === selected.id ? (
                    <div className="flex items-center gap-1.5">
                      <Button
                        type="button"
                        variant="danger"
                        size="sm"
                        onClick={() => void handleDeletePersona(selected.id, selected.name)}
                      >
                        Confirm delete
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setConfirmDeleteId(selected.id)}
                      aria-label="Delete persona"
                    >
                      <Trash2 className="h-4 w-4 text-crimson" />
                    </Button>
                  )}
                </div>
              </div>

              {/* Script selector */}
              <div className="grid gap-4 sm:grid-cols-2 border-t border-line pt-4">
                <div className="space-y-2">
                  <p className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
                    Preferred Reply Script
                  </p>
                  <div className="grid grid-cols-2 gap-2">
                    {(["arabizi", "arabic"] as const).map((script) => (
                      <button
                        key={script}
                        type="button"
                        onClick={() =>
                          void handleUpdate(
                            selected.id,
                            { script_preference: script },
                            "Script updated",
                            `Replies will default to ${script === "arabizi" ? "Arabizi (Latin + 3/7/9)" : "Arabic-script Darija"}.`,
                          )
                        }
                        className={cn(
                          "rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors cursor-pointer",
                          selected.script_preference === script
                            ? "border-accent bg-accent-soft text-accent-hover"
                            : "border-line bg-paper text-ink-muted hover:bg-surface-2",
                        )}
                      >
                        {script === "arabizi" ? "Arabizi · Slm khoya" : "العربية · سلام خويا"}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="space-y-2">
                  <p className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
                    Learned Signature Phrases
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {selected.sample_phrases.length > 0 ? (
                      selected.sample_phrases.map((phrase) => (
                        <span
                          key={phrase}
                          dir="auto"
                          className="rounded-lg border border-line bg-paper px-2.5 py-1 text-[12.5px] text-ink"
                        >
                          {phrase}
                        </span>
                      ))
                    ) : (
                      <span className="text-[12.5px] text-ink-subtle">
                        Upload and index chats to extract your phrases.
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </section>

            {/* Pre-Deployment Verification Report */}
            <section className="rounded-2xl border border-line bg-surface p-5">
              <div className="flex items-center justify-between gap-2 mb-3">
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-accent" />
                  <h3 className="font-display text-[17px] font-semibold text-ink">
                    Pre-Deployment Verification Report
                  </h3>
                </div>
                {selected.verification && (
                  <span className="font-mono text-[11px] text-ink-subtle">
                    Checked {formatRelativeTime(selected.verification.checked_at)}
                  </span>
                )}
              </div>

              {selected.verification ? (
                <div
                  className={cn(
                    "rounded-xl border p-4",
                    selected.verification.passed
                      ? "border-[#bddacd] bg-sage-soft/65"
                      : "border-[#e4cfa1] bg-brass-soft/80",
                  )}
                >
                  <div className="flex items-start gap-3">
                    {selected.verification.passed ? (
                      <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-sage" />
                    ) : (
                      <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-brass" />
                    )}
                    <div className="space-y-1.5">
                      <p className="text-[14px] font-semibold text-ink">
                        {selected.verification.passed
                          ? `Ready for live deployment — ${selected.verification.indexed_examples} examples verified`
                          : "Verification failed — blocked from live channels"}
                      </p>
                      {selected.verification.failures.length > 0 ? (
                        <ul className="list-disc pl-5 text-[13px] text-ink-muted space-y-1">
                          {selected.verification.failures.map((f) => (
                            <li key={f} dir="auto">{f}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-[13px] text-ink-muted">
                          Your knowledge store passed minimum count (10+ examples) and strict account isolation checks.
                        </p>
                      )}
                    </div>
                  </div>
                </div>
              ) : selected.status === "ready" ? (
                <div className="rounded-xl border border-[#bddacd] bg-sage-soft/65 px-4 py-4 text-[13px] text-ink flex items-center gap-2.5">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-sage" />
                  <span>Verified and ready for AI replies.</span>
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-line-strong bg-paper px-4 py-5 text-[13px] text-ink-muted">
                  Not indexed yet. Go to{" "}
                  <Link href="/ingestion" className="font-medium text-accent-hover underline">
                    Chat Ingestion
                  </Link>{" "}
                  to upload exports and verify this persona.
                </div>
              )}
            </section>

            {/* Privacy Guard */}
            <section className="rounded-2xl border border-line bg-surface p-5 space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-sage" />
                  <h3 className="font-display text-[17px] font-semibold text-ink">
                    Privacy Guard (Never Disclose)
                  </h3>
                </div>
                {!USE_MOCKS && (
                  <span className="text-[11.5px] text-ink-subtle">Enforced automatically on all replies</span>
                )}
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2">
                {(
                  [
                    ["hide_phone_numbers", "Personal phone numbers", "Scrub +213 / local digits"],
                    ["hide_ccp_rib", "CCP & RIP banking details", "Block BaridiMob / account leaks"],
                    ["hide_addresses", "Home & delivery addresses", "Prevent location disclosures"],
                    ["hide_passwords", "Passwords, OTPs & tokens", "Escalate credential prompts"],
                  ] as const
                ).map(([key, title, desc]) => (
                  <div
                    key={key}
                    className="flex items-center justify-between gap-3 rounded-xl border border-line bg-paper px-3.5 py-3"
                  >
                    <div>
                      <p className="text-[13px] font-semibold text-ink">{title}</p>
                      <p className="text-[11.5px] text-ink-muted">{desc}</p>
                    </div>
                    <Switch
                      checked={selected.privacy_guard[key]}
                      onCheckedChange={(checked) =>
                        void handleUpdate(selected.id, {
                          privacy_guard: {
                            ...selected.privacy_guard,
                            [key]: checked,
                          },
                        })
                      }
                      aria-label={title}
                    />
                  </div>
                ))}
              </div>
            </section>

            {/* Behavioral Rules Wizard */}
            <section className="rounded-2xl border border-line bg-surface p-5 space-y-4">
              <div>
                <h3 className="font-display text-[17px] font-semibold text-ink">
                  Behavioral Rules
                </h3>
                <p className="mt-0.5 text-[13px] text-ink-muted">
                  Tell Kifi what it must never say or strict instructions to follow on every reply.
                </p>
              </div>

              <form onSubmit={(e) => void handleAddRule(e)} className="flex flex-col gap-2.5 sm:flex-row">
                <select
                  value={ruleType}
                  onChange={(e) => setRuleType(e.target.value as BehavioralRuleType)}
                  aria-label="Rule type"
                  className="h-10 rounded-xl border border-line-strong bg-paper px-3 text-[13px] text-ink sm:w-[210px] focus:border-accent"
                >
                  <option value="negative_constraint">Never do (restriction)</option>
                  <option value="hardcoded_rule">Always do (instruction)</option>
                </select>
                <input
                  value={ruleText}
                  onChange={(e) => {
                    setRuleText(e.target.value);
                    if (ruleError) setRuleError(null);
                  }}
                  dir="auto"
                  placeholder="e.g. Never quote wholesale prices without escalation..."
                  className="h-10 flex-1 rounded-xl border border-line-strong bg-paper px-3 text-[13.5px] focus:border-accent"
                />
                <Button type="submit" size="md">
                  <Plus className="h-4 w-4" />
                  Add rule
                </Button>
              </form>
              {ruleError && (
                <p role="alert" className="text-[12.5px] text-crimson">
                  {ruleError}
                </p>
              )}

              {orderedRules.length === 0 ? (
                <p className="rounded-xl border border-dashed border-line-strong bg-paper px-4 py-6 text-center text-[13px] text-ink-muted">
                  No custom behavioral rules yet.
                </p>
              ) : (
                <ul className="space-y-2">
                  {orderedRules.map((rule, idx) => {
                    const isEditing = editingRuleId === rule.id;
                    return (
                      <li
                        key={rule.id}
                        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-paper px-3.5 py-2.5"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[10.5px] text-ink-subtle">
                              #{idx + 1}
                            </span>
                            <Badge
                              tone={
                                rule.rule_type === "negative_constraint"
                                  ? "crimson"
                                  : "accent"
                              }
                            >
                              {rule.rule_type === "negative_constraint"
                                ? "Never do"
                                : "Always do"}
                            </Badge>
                          </div>
                          {isEditing ? (
                            <div className="flex items-center gap-1.5 pt-1">
                              <input
                                value={editingRuleText}
                                onChange={(e) => setEditingRuleText(e.target.value)}
                                dir="auto"
                                aria-label="Edit behavioral rule content"
                                className="h-8 flex-1 rounded-lg border border-line-strong bg-surface px-2.5 text-[13px] focus:border-accent"
                              />
                              <button
                                type="button"
                                onClick={() => void handleSaveRuleEdit(selected.id, rule.id)}
                                className="rounded-lg bg-sage p-1.5 text-white hover:opacity-90 cursor-pointer"
                                aria-label="Save rule"
                              >
                                <Check className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => setEditingRuleId(null)}
                                className="rounded-lg p-1.5 text-ink-subtle hover:bg-surface-2 cursor-pointer"
                                aria-label="Cancel edit"
                              >
                                <X className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          ) : (
                            <p
                              dir="auto"
                              className={cn(
                                "text-[13px]",
                                rule.is_active ? "text-ink" : "text-ink-subtle line-through",
                              )}
                            >
                              {rule.content}
                            </p>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={idx === 0}
                            onClick={() => void handleMoveRule(selected.id, idx, -1)}
                            className="rounded-lg p-1 text-ink-subtle hover:bg-surface-2 hover:text-ink disabled:opacity-35 cursor-pointer"
                            aria-label="Move rule higher priority"
                          >
                            <ArrowUp className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={idx === orderedRules.length - 1}
                            onClick={() => void handleMoveRule(selected.id, idx, 1)}
                            className="rounded-lg p-1 text-ink-subtle hover:bg-surface-2 hover:text-ink disabled:opacity-35 cursor-pointer"
                            aria-label="Move rule lower priority"
                          >
                            <ArrowDown className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setEditingRuleId(rule.id);
                              setEditingRuleText(rule.content);
                            }}
                            className="rounded-lg p-1.5 text-ink-subtle hover:bg-surface-2 hover:text-ink cursor-pointer"
                            aria-label="Edit rule"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>
                          <Switch
                            checked={rule.is_active}
                            onCheckedChange={() =>
                              void handleToggleRule(selected.id, rule.id)
                            }
                            aria-label="Toggle behavioral rule"
                          />
                          <button
                            type="button"
                            onClick={() => void handleDeleteRule(selected.id, rule.id)}
                            className="rounded-lg p-1.5 text-ink-subtle hover:bg-surface-2 hover:text-crimson cursor-pointer"
                            aria-label="Delete rule"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          </div>
        ) : (
          <div className="rounded-2xl border border-dashed border-line-strong bg-surface p-10 text-center space-y-3 h-fit">
            <Sparkles className="mx-auto h-6 w-6 text-accent" />
            <p className="font-display text-[18px] font-semibold text-ink">
              Create your first persona
            </p>
            <p className="mx-auto max-w-md text-[13.5px] text-ink-muted">
              A persona defines your Darija writing style and reply rules. Create one to start uploading chat exports.
            </p>
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              <Plus className="h-4 w-4" />
              New persona
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
