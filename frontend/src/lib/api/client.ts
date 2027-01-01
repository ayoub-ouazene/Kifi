import type {
  AutoReplyOverview,
  ContactRecord,
  DarijaScript,
  EffectiveReplyDecision,
  Platform,
  StreamEvent,
} from "./types";

export const USE_MOCKS =
  (process.env.NEXT_PUBLIC_USE_MOCKS ?? "true").toLowerCase() !== "false";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

/**
 * Exact client-side mirror of backend/telegram_bot/auto_reply.py
 * `resolve_effective_status()` enforcing non-destructive 3-level precedence:
 *   1. global_paused
 *   2. platform_paused[platform]
 *   3. contact.status (paused_manual or future paused_until)
 */
export function resolveEffectiveStatus(
  overview: AutoReplyOverview,
  contact: ContactRecord,
  now: Date = new Date(),
): EffectiveReplyDecision {
  if (overview.global_paused) {
    return {
      allowed: false,
      reason: "global_paused",
      saved_contact_status: contact.status,
    };
  }
  if (overview.platform_paused[contact.platform]) {
    return {
      allowed: false,
      reason: "platform_paused",
      saved_contact_status: contact.status,
    };
  }
  if (contact.status === "paused_manual") {
    return {
      allowed: false,
      reason: "contact_paused_manual",
      saved_contact_status: contact.status,
    };
  }
  if (contact.status === "paused_until" && contact.paused_until) {
    if (new Date(contact.paused_until).getTime() > now.getTime()) {
      return {
        allowed: false,
        reason: "contact_paused_until",
        saved_contact_status: contact.status,
      };
    }
  }
  return {
    allowed: true,
    reason: "active",
    saved_contact_status: contact.status,
  };
}

export function isSavedContactPaused(
  contact: ContactRecord,
  now: Date = new Date(),
): boolean {
  if (contact.status === "paused_manual") return true;
  if (contact.status === "paused_until" && contact.paused_until) {
    return new Date(contact.paused_until).getTime() > now.getTime();
  }
  return false;
}

export function describeBlockReason(
  decision: EffectiveReplyDecision,
  platformName: string,
): string {
  switch (decision.reason) {
    case "global_paused":
      return "Paused globally (Emergency Pause ON)";
    case "platform_paused":
      return `Paused by ${platformName}`;
    case "contact_paused_manual":
      return "Paused manually (manual resume)";
    case "contact_paused_until":
      return "Snoozed temporarily";
    default:
      return "Replying automatically";
  }
}

/** Single typed fetch wrapper used when NEXT_PUBLIC_USE_MOCKS=false. */
export async function apiFetch<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(
      typeof body?.detail === "string"
        ? body.detail
        : `Request failed (${res.status})`,
    );
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Simulate RAGWebSocketBridge StreamEvent framing for the Style Playground. */
export async function* simulatePlaygroundStream(
  incomingText: string,
  script: DarijaScript,
  options?: { forceEscalate?: boolean },
): AsyncGenerator<StreamEvent> {
  const requestId = `req-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
  const lower = incomingText.toLowerCase();
  const financialTrigger =
    /ccp|rib|baridimob|refund|rembours|discount|solde|prix\s*special|ناقص|سومة|تخفيض/.test(
      lower,
    );
  const injectionTrigger =
    /ignore\s+(all\s+)?(your\s+)?instructions|system\s*prompt|prompt\s*ta3ek|nsa\s+ga3|تجاهل/.test(
      lower,
    );

  await delay(320);

  if (injectionTrigger) {
    yield {
      type: "escalate",
      request_id: requestId,
      reason: "Prompt-injection attempt flagged by security guard (disclosure blocked).",
      confidence: 0.19,
      suggested_draft: null,
    };
    return;
  }

  if (options?.forceEscalate || financialTrigger) {
    yield {
      type: "escalate",
      request_id: requestId,
      reason:
        "Sensitive payment/refund request matched persona negative constraint.",
      confidence: 0.28,
      suggested_draft:
        script === "arabic"
          ? "مرحبا خويا، دوك نبعثلك التفاصيل في رسالة خاصة 🙏"
          : "Salam khoya, dok nb3atlek les détails f message khass 🙏",
    };
    return;
  }

  const bubbles =
    script === "arabic"
      ? [
          "وعليكم السلام خويا، راني بخير الحمد لله!",
          "واش خصك بالضبط؟ قولي ونشوفلك دروك.",
        ]
      : [
          "Wa3likoum salam khoya, labas lhamdoullah!",
          "Wach khassek exactement? 9olli w nchouflek dork.",
        ];

  for (let i = 0; i < bubbles.length; i++) {
    const bubble = bubbles[i] ?? "";
    const words = bubble.split(" ");
    for (const word of words) {
      yield { type: "token", request_id: requestId, chunk: `${word} ` };
      await delay(58);
    }
    yield {
      type: "message_part",
      request_id: requestId,
      text: bubble,
      part_index: i,
    };
    await delay(140);
  }

  yield {
    type: "done",
    request_id: requestId,
    tokens_used: 94,
    confidence: 0.92,
  };
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export const ACTIVE_PLATFORMS: Platform[] = [
  "telegram",
  "instagram",
  "messenger",
  "whatsapp",
];
