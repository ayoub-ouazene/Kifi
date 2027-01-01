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
