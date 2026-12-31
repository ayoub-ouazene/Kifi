import type { Platform } from "@/lib/api/types";
import { cn } from "@/lib/utils";

/** Original geometric Kifi mark: twin mirroring dialogue tiles in terracotta + ink. */
export function KifiLogo({
  variant = "light",
  showWordmark = true,
  className,
}: {
  variant?: "light" | "dark";
  showWordmark?: boolean;
  className?: string;
}) {
  const tileColor = variant === "dark" ? "#F2EDE4" : "#141816";
  const textColor = variant === "dark" ? "text-obsidian-ink" : "text-ink";

  return (
    <span className={cn("inline-flex items-center gap-2.5 select-none", className)}>
      <svg
        width="28"
        height="28"
        viewBox="0 0 28 28"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
        className="shrink-0"
      >
        <rect x="2" y="4" width="15" height="14" rx="4" fill={tileColor} />
        <path d="M5 18L2 22V15H8L5 18Z" fill={tileColor} />
        <rect x="11" y="10" width="15" height="14" rx="4" fill="#C4502A" />
        <path d="M23 24L26 27V21H20L23 24Z" fill="#C4502A" />
        <rect
          x="15.5"
          y="14.5"
          width="6"
          height="5"
          rx="1.5"
          transform="rotate(45 18.5 17)"
          fill="#FFFDF9"
        />
      </svg>
      {showWordmark && (
        <span
          className={cn(
            "font-display text-[20px] font-semibold tracking-[-0.03em]",
            textColor,
          )}
        >
          kifi
        </span>
      )}
    </span>
  );
}

/** Crisp inline marks for the 4 active platforms only. */
export function PlatformIcon({
  platform,
  className,
}: {
  platform: Platform;
  className?: string;
}) {
  switch (platform) {
    case "telegram":
      return (
        <svg viewBox="0 0 24 24" fill="currentColor" className={cn("h-4 w-4", className)} aria-hidden="true">
          <path d="M20.665 3.717l-17.73 6.837c-1.21.486-1.203 1.161-.222 1.462l4.552 1.42 10.532-6.645c.498-.303.953-.14.579.192l-8.533 7.701h-.002l.002.001-.314 4.692c.46 0 .663-.211.921-.46l2.211-2.15 4.599 3.397c.848.467 1.457.227 1.668-.785l3.019-14.228c.309-1.239-.473-1.8-1.282-1.434z" />
        </svg>
      );
    case "instagram":
      return (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" className={cn("h-4 w-4", className)} aria-hidden="true">
          <rect x="3" y="3" width="18" height="18" rx="5" />
          <circle cx="12" cy="12" r="4" />
          <circle cx="17.2" cy="6.8" r="1" fill="currentColor" stroke="none" />
        </svg>
      );
    case "messenger":
      return (
        <svg viewBox="0 0 24 24" fill="currentColor" className={cn("h-4 w-4", className)} aria-hidden="true">
          <path d="M12 2C6.477 2 2 6.145 2 11.243c0 2.91 1.448 5.505 3.71 7.202V22l3.386-1.858c.91.253 1.878.39 2.904.39 5.523 0 10-4.144 10-9.289C22 6.145 17.523 2 12 2zm1.008 12.463l-2.55-2.721-4.97 2.721 5.468-5.805 2.613 2.721 4.907-2.721-5.468 5.805z" />
        </svg>
      );
    case "whatsapp":
      return (
        <svg viewBox="0 0 24 24" fill="currentColor" className={cn("h-4 w-4", className)} aria-hidden="true">
          <path d="M12.04 2C6.58 2 2.13 6.45 2.13 11.91c0 1.75.46 3.45 1.32 4.95L2 22l5.28-1.38a9.9 9.9 0 004.76 1.21h.01c5.46 0 9.91-4.45 9.91-9.91A9.85 9.85 0 0019.05 4.9 9.85 9.85 0 0012.04 2zm5.79 14.08c-.24.68-1.42 1.3-1.95 1.38-.5.08-1.13.11-1.82-.11-.42-.13-.96-.31-1.65-.61-2.9-1.25-4.79-4.17-4.94-4.36-.14-.2-1.18-1.57-1.18-2.99 0-1.42.75-2.12 1.01-2.41.27-.29.58-.36.77-.36.19 0 .39 0 .56.01.18.01.42-.07.66.5.24.58.82 2 .89 2.14.07.14.12.31.02.5-.1.2-.14.31-.29.48-.14.17-.3.38-.43.51-.14.14-.29.3-.13.59.17.29.75 1.24 1.61 2 1.11.99 2.04 1.3 2.33 1.44.29.14.46.12.63-.07.17-.2.72-.84.91-1.13.2-.29.39-.24.65-.14.27.1 1.69.8 1.98.94.29.14.48.22.55.34.07.12.07.7-.17 1.38z" />
        </svg>
      );
  }
}

export function platformTint(platform: Platform): string {
  switch (platform) {
    case "telegram":
      return "bg-[#e3eff7] text-[#1a5b85]";
    case "instagram":
      return "bg-[#f6e4ea] text-[#9b325b]";
    case "messenger":
      return "bg-[#e5ebfa] text-[#28489c]";
    case "whatsapp":
      return "bg-sage-soft text-sage";
  }
}
