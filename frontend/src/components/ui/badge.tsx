import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type BadgeTone = "neutral" | "sage" | "accent" | "brass" | "crimson" | "obsidian";

export function Badge({
  children,
  tone = "neutral",
  className,
}: {
  children: ReactNode;
  tone?: BadgeTone;
  className?: string;
}) {
  const tones: Record<BadgeTone, string> = {
    neutral: "bg-surface-2 text-ink-muted border-line",
    sage: "bg-sage-soft text-sage border-[#bddacd]",
    accent: "bg-accent-soft text-accent-hover border-[#e9c5b6]",
    brass: "bg-brass-soft text-brass border-[#e4cfa1]",
    crimson: "bg-crimson-soft text-crimson border-[#e7bec2]",
    obsidian: "bg-obsidian text-obsidian-ink border-obsidian-line",
  };

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium whitespace-nowrap",
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
