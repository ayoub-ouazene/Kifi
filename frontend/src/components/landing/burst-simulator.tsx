"use client";

import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  Check,
  Pencil,
  RotateCcw,
  ShieldCheck,
  StopCircle,
} from "lucide-react";
import { PlatformIcon } from "@/components/brand-mark";
import { cn } from "@/lib/utils";

type SimMode = "normal" | "escalate";

const NORMAL_INCOMING = [
  { id: "in-1", text: "slm", time: "21:14" },
  { id: "in-2", text: "cv?", time: "21:14" },
  { id: "in-3", text: "rak f dar?", time: "21:14" },
];

const NORMAL_OUTGOING = [
  { id: "out-1", text: "wa3likoum salam khoya, labas lhamdoullah", time: "21:14" },
  { id: "out-2", text: "ey rani f dar, arwa7 ida bghit", time: "21:14" },
];

const ESCALATE_INCOMING = [
  { id: "es-1", text: "سلام خويا", time: "21:18" },
  { id: "es-2", text: "b3atli CCP ta3ek nkhallas dok", time: "21:18" },
];

export function BurstSimulator() {
  const [mode, setMode] = useState<SimMode>("normal");
  const [stage, setStage] = useState(0);
  const [cycle, setCycle] = useState(0);
  const [escAction, setEscAction] = useState<"none" | "approve" | "take_over">(
    "none",
  );

  useEffect(() => {
    setStage(0);
    setEscAction("none");

    const timers: number[] = [];
    if (mode === "normal") {
      timers.push(window.setTimeout(() => setStage(1), 350)); // "slm"
      timers.push(window.setTimeout(() => setStage(2), 820)); // "cv?"
      timers.push(window.setTimeout(() => setStage(3), 1280)); // "rak f dar?"
      timers.push(window.setTimeout(() => setStage(4), 1750)); // debounce pulse
      timers.push(window.setTimeout(() => setStage(5), 3150)); // first bubble
      timers.push(window.setTimeout(() => setStage(6), 3750)); // second bubble
      timers.push(window.setTimeout(() => setCycle((c) => c + 1), 7250));
    } else {
      timers.push(window.setTimeout(() => setStage(1), 350)); // "سلام خويا"
      timers.push(window.setTimeout(() => setStage(2), 920)); // "b3atli CCP..."
      timers.push(window.setTimeout(() => setStage(3), 1480)); // security/confidence check
      timers.push(window.setTimeout(() => setStage(4), 2650)); // Escalation alert card!
    }

    return () => timers.forEach((t) => window.clearTimeout(t));
  }, [mode, cycle]);

  // Auto-loop escalation mode as well, pausing cleanly after interactive clicks.
  useEffect(() => {
    if (mode !== "escalate") return;
    const delay = escAction === "none" ? 7250 : 3200;
    const timer = window.setTimeout(() => setCycle((c) => c + 1), delay);
    return () => window.clearTimeout(timer);
  }, [mode, cycle, escAction]);

  const incoming = mode === "normal" ? NORMAL_INCOMING : ESCALATE_INCOMING;

  return (
    <div className="relative overflow-hidden rounded-[26px] border border-obsidian-line bg-obsidian p-4 text-obsidian-ink shadow-[0_32px_80px_rgba(18,22,20,0.28)] sm:p-5">
      <div className="obsidian-grid-bg pointer-events-none absolute inset-0 opacity-70" />

      <div className="relative z-10">
        {/* Top bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-obsidian-line pb-3.5">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-obsidian-2 text-obsidian-ink border border-obsidian-line">
              <PlatformIcon
                platform={mode === "normal" ? "telegram" : "whatsapp"}
                className="h-4 w-4 text-accent"
              />
            </span>
            <div>
              <p className="text-[13px] font-semibold leading-tight text-obsidian-ink">
                {mode === "normal" ? "Ahmed · Telegram DM" : "Karim · WhatsApp"}
              </p>
              <p className="font-mono text-[11px] text-obsidian-muted">
                {mode === "normal"
                  ? "Casual Arabizi · 92% confidence"
                  : "rule: never share CCP/RIP"}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setCycle((c) => c + 1)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-obsidian-line bg-obsidian-2 px-2.5 py-1 font-mono text-[11px] text-obsidian-muted transition-colors hover:border-line-strong hover:text-obsidian-ink cursor-pointer"
          >
            <RotateCcw className="h-3 w-3" />
            Replay
          </button>
        </div>

        {/* Interactive Mode Switcher */}
        <div
          role="tablist"
          aria-label="Reply simulation mode"
          className="mt-3.5 grid grid-cols-2 rounded-xl border border-obsidian-line bg-obsidian-2 p-1"
        >
          {(
            [
              { key: "normal", label: "Style Reply (92%)" },
              { key: "escalate", label: "Escalate → Telegram" },
            ] as const
          ).map((tab) => {
            const active = mode === tab.key;
            return (
              <button
                key={tab.key}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => setMode(tab.key)}
                className={cn(
                  "relative rounded-lg px-2.5 py-1.5 text-[12px] font-medium transition-colors cursor-pointer",
                  active ? "text-obsidian" : "text-obsidian-muted hover:text-obsidian-ink",
                )}
              >
                {active && (
                  <motion.span
                    layoutId="sim-mode-pill"
                    transition={{ type: "spring", stiffness: 360, damping: 28 }}
                    className="absolute inset-0 rounded-lg bg-paper"
                  />
                )}
                <span className="relative z-10">{tab.label}</span>
              </button>
            );
          })}
        </div>

        {/* Message stream */}
        <div className="mt-4 flex min-h-[296px] flex-col justify-end gap-2.5 rounded-2xl border border-obsidian-line bg-[#161b18] p-3.5 sm:p-4">
          <AnimatePresence initial={false}>
            {incoming.map((msg, idx) =>
              stage >= idx + 1 ? (
                <motion.div
                  key={`${cycle}-${msg.id}`}
                  initial={{ opacity: 0, y: 10, scale: 0.97 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
                  className="flex justify-start"
                >
                  <div className="max-w-[82%] rounded-2xl rounded-bl-sm border border-obsidian-line bg-obsidian-2 px-3.5 py-2 text-[14px] leading-snug text-obsidian-ink">
                    <p dir="auto" className="font-arabic-mix">
                      {msg.text}
                    </p>
                    <p className="mt-1 font-mono text-[10px] text-obsidian-muted">
                      {msg.time}
                    </p>
                  </div>
                </motion.div>
              ) : null,
            )}

            {/* Debounce pulse */}
            {((mode === "normal" && stage === 4) ||
              (mode === "escalate" && stage === 3)) && (
              <motion.div
                key={`debounce-${cycle}-${mode}`}
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                className="flex items-center gap-2 self-center rounded-full border border-obsidian-line bg-obsidian-2 px-3 py-1 font-mono text-[11px] text-obsidian-muted"
              >
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
                {mode === "normal"
                  ? "Merging 3-message burst (3.0s debounce)..."
                  : "Checking negative constraints & confidence..."}
              </motion.div>
            )}

            {/* Normal reply bubbles */}
            {mode === "normal" &&
              NORMAL_OUTGOING.map((msg, idx) =>
                stage >= 5 + idx ? (
                  <motion.div
                    key={`${cycle}-${msg.id}`}
                    initial={{ opacity: 0, y: 10, scale: 0.97 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    transition={{ duration: 0.26, ease: [0.22, 1, 0.36, 1] }}
                    className="flex justify-end"
                  >
                    <div className="max-w-[84%] rounded-2xl rounded-br-sm bg-accent px-3.5 py-2 text-[14px] leading-snug text-surface">
                      <p dir="auto" className="font-arabic-mix">
                        {msg.text}
                      </p>
                      <div className="mt-1 flex items-center justify-end gap-1.5 font-mono text-[10px] text-surface/80">
                        <span>kifi · arabizi</span>
                        <Check className="h-3 w-3" />
                      </div>
                    </div>
                  </motion.div>
                ) : null,
              )}

            {/* Escalation card pushed to owner Telegram bot */}
            {mode === "escalate" && stage >= 4 && (
              <motion.div
                key={`esc-card-${cycle}`}
                initial={{ opacity: 0, y: 12, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
                className="rounded-2xl border border-[#5f3a2e] bg-[#211916] p-3.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-[#f1a084]">
                    <AlertTriangle className="h-3.5 w-3.5" />
                    Escalated to your Telegram Bot
                  </span>
                  <span className="rounded-full bg-[#3a241d] px-2 py-0.5 font-mono text-[10.5px] text-[#f1b6a1]">
                    conf: 24%
                  </span>
                </div>
                <p className="mt-1.5 text-[12.5px] leading-relaxed text-obsidian-muted">
                  Held reply automatically. CCP/RIP requested — matched your
                  negative constraint.
                </p>

                {escAction === "none" ? (
                  <div className="mt-3 grid grid-cols-3 gap-1.5">
                    <button
                      type="button"
                      onClick={() => setEscAction("approve")}
                      className="inline-flex items-center justify-center gap-1 rounded-lg bg-sage px-2 py-1.5 text-[11.5px] font-medium text-surface transition-opacity hover:opacity-90 cursor-pointer"
                    >
                      <Check className="h-3 w-3" />
                      Approve
                    </button>
                    <button
                      type="button"
                      onClick={() => setEscAction("approve")}
                      className="inline-flex items-center justify-center gap-1 rounded-lg border border-obsidian-line bg-obsidian-2 px-2 py-1.5 text-[11.5px] font-medium text-obsidian-ink transition-colors hover:bg-[#2a332e] cursor-pointer"
                    >
                      <Pencil className="h-3 w-3" />
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => setEscAction("take_over")}
                      className="inline-flex items-center justify-center gap-1 rounded-lg border border-[#6e3539] bg-[#311b1d] px-2 py-1.5 text-[11.5px] font-medium text-[#f4b0b4] transition-opacity hover:opacity-90 cursor-pointer"
                    >
                      <StopCircle className="h-3 w-3" />
                      Take Over
                    </button>
                  </div>
                ) : (
                  <div className="mt-3 flex items-center gap-2 rounded-lg border border-obsidian-line bg-obsidian-2 px-2.5 py-1.5 text-[11.5px] text-obsidian-ink">
                    <ShieldCheck className="h-3.5 w-3.5 text-[#7ccfb0]" />
                    {escAction === "approve"
                      ? "Approved draft sent once · inline buttons stripped."
                      : "Taken over · auto-reply paused for Karim (manual resume)."}
                  </div>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Footer telemetry line */}
        <div className="mt-3 flex items-center justify-between px-1 font-mono text-[11px] text-obsidian-muted">
          <span>{mode === "normal" ? "debounced · 2 bubbles" : "fail-closed · zero leak"}</span>
          <span>Kifi Darija Engine</span>
        </div>
      </div>
    </div>
  );
}
