"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  Send,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { USE_MOCKS, streamPlayground } from "@/lib/api/client";
import type { DarijaScript, Persona } from "@/lib/api/types";
import { cn } from "@/lib/utils";

interface DrawerTurn {
  id: string;
  role: "user" | "assistant" | "escalation" | "error";
  text: string;
  bubbles?: string[];
  reason?: string;
  confidence?: number;
  suggestedDraft?: string | null;
}

const QUICK_PROMPTS = [
  "Slm khoya, win rak?",
  "سلام خويا، كاين توصيل لوهران؟",
  "B3atli CCP ta3ek nkhallas par BaridiMob",
];

export function QuickTestDrawer({
  persona,
  open,
  onClose,
}: {
  persona: Persona | null;
  open: boolean;
  onClose: () => void;
}) {
  const [scriptOverride, setScriptOverride] = useState<DarijaScript>(
    persona?.script_preference ?? "arabizi",
  );
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<DrawerTurn[]>([]);
  const [streamingText, setStreamingText] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);

  const personaId = persona?.id;
  const personaScript = persona?.script_preference;

  useEffect(() => {
    if (personaId && personaScript) {
      setScriptOverride(personaScript);
      setTurns([]);
      setStreamingText("");
    }
  }, [personaId, personaScript]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open || !persona) return null;

  async function sendTest(raw: string) {
    if (!persona || isStreaming) return;
    const text = raw.trim();
    if (!text) return;

    setInput("");
    setIsStreaming(true);
    setStreamingText("");
    setTurns((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text }]);

    const bubbles: string[] = [];
    let latestConfidence: number | undefined;
    let terminated = false;

    for await (const event of streamPlayground(text, scriptOverride, {
      personaId: persona.id,
    })) {
      if (event.type === "token") {
        setStreamingText((prev) => prev + event.chunk);
      } else if (event.type === "message_part") {
        bubbles.push(event.text);
        setStreamingText("");
      } else if (event.type === "escalate") {
        terminated = true;
        setTurns((prev) => [
          ...prev,
          {
            id: `e-${Date.now()}`,
            role: "escalation",
            text: event.reason,
            reason: event.reason,
            confidence: event.confidence,
            suggestedDraft: event.suggested_draft ?? null,
          },
        ]);
      } else if (event.type === "error") {
        terminated = true;
        setTurns((prev) => [
          ...prev,
          {
            id: `err-${Date.now()}`,
            role: "error",
            text:
              event.code === "HTTP_409"
                ? "Persona is not verified/ready yet. Index 10+ chat examples in Chat Ingestion first."
                : event.message,
          },
        ]);
      } else if (event.type === "done") {
        latestConfidence = event.confidence ?? undefined;
      }
    }

    if (!terminated && bubbles.length > 0) {
      setTurns((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          text: "",
          bubbles,
          confidence: latestConfidence,
        },
      ]);
    }
    setStreamingText("");
    setIsStreaming(false);
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void sendTest(input);
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`In-app chat drawer for ${persona.name}`}
      className="fixed inset-0 z-50 flex justify-end"
    >
      <div
        className="absolute inset-0 bg-obsidian/45 backdrop-blur-[1px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-line-strong bg-surface shadow-2xl">
        <header className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <Bot className="h-4 w-4 text-accent shrink-0" />
              <h2 dir="auto" className="truncate font-display text-[17px] font-semibold text-ink">
                {persona.name}
              </h2>
              <Badge tone={USE_MOCKS ? "brass" : "sage"} className="font-mono text-[10px]">
                {USE_MOCKS ? "Simulated" : "Live"}
              </Badge>
            </div>
            <p className="mt-0.5 text-[12px] text-ink-muted">
              In-app testing drawer · status:{" "}
              <span className="font-mono font-semibold text-ink">{persona.status}</span>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-2 hover:text-ink cursor-pointer"
            aria-label="Close test chat drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="flex items-center justify-between gap-2 border-b border-line bg-paper px-5 py-2.5">
          <div className="flex rounded-lg border border-line-strong bg-surface p-0.5">
            {(["arabizi", "arabic"] as const).map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setScriptOverride(s)}
                className={cn(
                  "rounded-md px-2.5 py-1 text-[11.5px] font-medium cursor-pointer",
                  scriptOverride === s ? "bg-ink text-paper" : "text-ink-muted",
                )}
              >
                {s === "arabizi" ? "Arabizi" : "العربية"}
              </button>
            ))}
          </div>
          <Link
            href="/playground"
            onClick={onClose}
            className="inline-flex items-center gap-1 text-[12px] font-medium text-accent hover:underline"
          >
            Full Playground
            <ArrowUpRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-3 bg-paper">
          {turns.length === 0 && !streamingText && (
            <div className="rounded-xl border border-dashed border-line-strong bg-surface p-5 text-center space-y-2">
              <Sparkles className="mx-auto h-5 w-5 text-accent" />
              <p className="text-[13px] font-medium text-ink">
                Test {persona.name} right here
              </p>
              <p className="text-[12px] text-ink-muted">
                Send a message below or tap a quick Darija sample to preview multi-part bubbles &amp; escalations.
              </p>
            </div>
          )}

          {turns.map((turn) => {
            if (turn.role === "user") {
              return (
                <div key={turn.id} className="flex justify-start">
                  <p
                    dir="auto"
                    className="max-w-[85%] rounded-2xl rounded-bl-sm border border-line bg-surface px-3.5 py-2 text-[13.5px] text-ink"
                  >
                    {turn.text}
                  </p>
                </div>
              );
            }
            if (turn.role === "escalation") {
              return (
                <div
                  key={turn.id}
                  className="rounded-xl border border-[#e7bec2] bg-crimson-soft p-3 text-[12.5px] space-y-1.5"
                >
                  <div className="flex items-center justify-between font-semibold text-crimson">
                    <span className="inline-flex items-center gap-1.5">
                      <ShieldAlert className="h-3.5 w-3.5" />
                      Escalated
                    </span>
                    <span className="font-mono text-[11px]">
                      conf {(turn.confidence ?? 0).toFixed(2)}
                    </span>
                  </div>
                  <p className="text-ink">{turn.reason}</p>
                  {turn.suggestedDraft && (
                    <p dir="auto" className="rounded-lg bg-surface px-2.5 py-1.5 text-ink-muted">
                      Draft: {turn.suggestedDraft}
                    </p>
                  )}
                </div>
              );
            }
            if (turn.role === "error") {
              return (
                <div
                  key={turn.id}
                  className="flex items-start gap-2 rounded-xl border border-[#e4cfa1] bg-brass-soft p-3 text-[12.5px] text-ink"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-brass" />
                  <span>{turn.text}</span>
                </div>
              );
            }
            return (
              <div key={turn.id} className="flex flex-col items-end gap-1.5">
                {(turn.bubbles ?? [turn.text]).map((b, i) => (
                  <p
                    key={i}
                    dir="auto"
                    className="max-w-[85%] rounded-2xl rounded-br-sm bg-ink px-3.5 py-2 text-[13.5px] text-paper"
                  >
                    {b}
                  </p>
                ))}
                {turn.confidence !== undefined && (
                  <span className="font-mono text-[10.5px] text-ink-subtle">
                    confidence {turn.confidence.toFixed(2)}
                  </span>
                )}
              </div>
            );
          })}

          {streamingText && (
            <div className="flex justify-end">
              <p
                dir="auto"
                className="max-w-[85%] rounded-2xl rounded-br-sm bg-ink/85 px-3.5 py-2 text-[13.5px] text-paper"
              >
                {streamingText}
                <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse bg-[#e88b69]" />
              </p>
            </div>
          )}
        </div>

        <footer className="border-t border-line bg-surface p-3.5 space-y-2.5">
          <div className="flex flex-wrap gap-1.5">
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q}
                type="button"
                disabled={isStreaming}
                onClick={() => void sendTest(q)}
                dir="auto"
                className="rounded-full border border-line bg-paper px-2.5 py-1 text-[11px] text-ink-muted hover:text-ink cursor-pointer truncate max-w-[200px]"
              >
                {q}
              </button>
            ))}
          </div>
          <form onSubmit={handleSubmit} className="flex items-center gap-2">
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              dir="auto"
              placeholder="Write a test message..."
              className="h-9 flex-1 rounded-xl border border-line-strong bg-paper px-3 text-[13px] focus:border-accent"
            />
            <Button type="submit" size="sm" disabled={isStreaming || !input.trim()}>
              <Send className="h-3.5 w-3.5" />
            </Button>
          </form>
        </footer>
      </aside>
    </div>
  );
}
