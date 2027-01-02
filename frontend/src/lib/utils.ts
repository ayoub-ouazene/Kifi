import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDzd(value: number): string {
  return `${new Intl.NumberFormat("en-DZ", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  }).format(value)} DZD`;
}

export function formatRelativeTime(iso: string): string {
  const date = new Date(iso);
  const diffMs = Date.now() - date.getTime();
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return date.toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
}

export function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  return date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

export function platformLabel(platform: string): string {
  switch (platform) {
    case "telegram":
      return "Telegram";
    case "instagram":
      return "Instagram";
    case "messenger":
      return "Messenger";
    case "whatsapp":
      return "WhatsApp";
    default:
      return platform;
  }
}

export function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"] as const;
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  const rounded = idx <= 1 ? Math.round(value) : Number(value.toFixed(1));
  return `${rounded} ${units[idx]}`;
}

export function formatApiErrorMessage(raw: string, status?: number): string {
  const bytesMatch = raw.match(/(\d{5,})\s*bytes\b/i);
  if (
    status === 413 ||
    /exceeds maximum allowed size/i.test(raw) ||
    bytesMatch
  ) {
    const limitLabel = bytesMatch
      ? formatBytes(Number(bytesMatch[1]))
      : "100 MB";
    return `Your ZIP file is larger than the ${limitLabel} upload limit. Re-export your chat without media (text only) and try again.`;
  }
  return raw;
}
