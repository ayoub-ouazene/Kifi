import type {
  AutoReplyOverview,
  BehavioralRule,
  BehavioralRuleType,
  ContactRecord,
  DarijaScript,
  EffectiveReplyDecision,
  GenerateReplyResponse,
  Persona,
  Platform,
  StreamEvent,
  UserProfile,
  WarehouseConversationSummary,
  ZipUploadResult,
} from "./types";

export const USE_MOCKS =
  (process.env.NEXT_PUBLIC_USE_MOCKS ?? "true").toLowerCase() !== "false";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

const TOKEN_STORAGE_KEY = "kifi_access_token";

export function getAccessToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setAccessToken(token: string): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

export function clearAccessToken(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
}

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

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

/** Single typed fetch wrapper used when NEXT_PUBLIC_USE_MOCKS=false. */
export async function apiFetch<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const token = getAccessToken();
  const isFormData =
    typeof FormData !== "undefined" && init?.body instanceof FormData;
  const headers = new Headers(init?.headers);
  if (!isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: "include",
    headers,
  });

  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail =
      typeof body?.detail === "string"
        ? body.detail
        : `Request failed (${res.status})`;
    if (res.status === 401) {
      clearAccessToken();
    }
    throw new ApiError(detail, res.status);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// Backend API contracts & response adapters (live mode)
// ---------------------------------------------------------------------------

interface BackendUser {
  id: string;
  email: string | null;
  auth_provider: "local" | "google" | "meta";
  g_balance: number | string;
  is_premium: boolean;
  is_active: boolean;
}

interface BackendTokenResponse {
  access_token: string;
  token_type: string;
  user: BackendUser;
}

interface BackendRule {
  id: string;
  persona_id: string;
  rule_type: BehavioralRuleType;
  content: string;
  priority: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

interface BackendPersona {
  id: string;
  user_id: string;
  name: string;
  description: string | null;
  status: "pending" | "indexing" | "ready" | "failed";
  limit_balance: number | string;
  consumption: number | string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  behavioral_rules?: BackendRule[];
}

export interface BackendRagIndexResult {
  persona_id: string;
  conversations_indexed: number;
  messages_indexed: number;
  chunks_created: number;
  vectors_upserted: number;
  persona_status: string | null;
  verification: Persona["verification"];
  warnings: string[];
}

function adaptUser(raw: BackendUser): UserProfile {
  return {
    id: raw.id,
    email: raw.email,
    name: raw.email?.split("@")[0] ?? "Workspace Owner",
    auth_provider: raw.auth_provider,
    g_balance: Number(raw.g_balance ?? 0),
    is_premium: raw.is_premium,
    is_active: raw.is_active,
    telegram_chat_id: null,
    telegram_username: null,
    global_auto_reply_paused: false,
  };
}

function adaptPersona(raw: BackendPersona): Persona {
  return {
    id: raw.id,
    user_id: raw.user_id,
    name: raw.name,
    description: raw.description,
    script_preference: "arabizi",
    status: raw.status,
    limit_balance: Number(raw.limit_balance ?? 0),
    consumption: Number(raw.consumption ?? 0),
    is_active: raw.is_active,
    indexed_examples: 0,
    sample_phrases: [],
    privacy_guard: {
      hide_phone_numbers: true,
      hide_ccp_rib: true,
      hide_addresses: true,
      hide_passwords: true,
    },
    verification: null,
    created_at: raw.created_at,
    updated_at: raw.updated_at,
    behavioral_rules: (raw.behavioral_rules ?? []).map((r) => ({ ...r })),
  };
}

export async function loginApi(
  email: string,
  password: string,
): Promise<UserProfile> {
  const res = await apiFetch<BackendTokenResponse>("/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setAccessToken(res.access_token);
  return adaptUser(res.user);
}

export async function registerApi(
  email: string,
  password: string,
): Promise<UserProfile> {
  const res = await apiFetch<BackendTokenResponse>("/register", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setAccessToken(res.access_token);
  return adaptUser(res.user);
}

export async function logoutApi(): Promise<void> {
  try {
    await apiFetch<{ status: string }>("/logout", { method: "POST" });
  } finally {
    clearAccessToken();
  }
}

export async function getMeApi(): Promise<UserProfile> {
  const res = await apiFetch<BackendUser>("/me");
  return adaptUser(res);
}

export async function listPersonasApi(): Promise<Persona[]> {
  const res = await apiFetch<BackendPersona[]>("/personas");
  return res.map(adaptPersona);
}

export async function createPersonaApi(input: {
  name: string;
  description?: string | null;
  limit_balance?: number;
}): Promise<Persona> {
  const res = await apiFetch<BackendPersona>("/personas", {
    method: "POST",
    body: JSON.stringify(input),
  });
  return adaptPersona(res);
}

export async function updatePersonaApi(
  personaId: string,
  patch: Partial<{
    name: string;
    description: string | null;
    limit_balance: number;
    is_active: boolean;
  }>,
): Promise<Persona> {
  const res = await apiFetch<BackendPersona>(`/personas/${personaId}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
  return adaptPersona(res);
}

export async function deletePersonaApi(personaId: string): Promise<void> {
  await apiFetch<void>(`/personas/${personaId}`, { method: "DELETE" });
}

export async function createRuleApi(
  personaId: string,
  ruleType: BehavioralRuleType,
  content: string,
): Promise<BehavioralRule> {
  return apiFetch<BackendRule>(`/personas/${personaId}/rules`, {
    method: "POST",
    body: JSON.stringify({ rule_type: ruleType, content, priority: 10 }),
  });
}

export async function updateRuleApi(
  personaId: string,
  ruleId: string,
  patch: Partial<Pick<BehavioralRule, "is_active" | "content" | "priority">>,
): Promise<BehavioralRule> {
  return apiFetch<BackendRule>(`/personas/${personaId}/rules/${ruleId}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export async function deleteRuleApi(
  personaId: string,
  ruleId: string,
): Promise<void> {
  await apiFetch<void>(`/personas/${personaId}/rules/${ruleId}`, {
    method: "DELETE",
  });
}

export async function uploadZipApi(
  personaId: string,
  ownerName: string,
  file: File,
): Promise<ZipUploadResult> {
  const form = new FormData();
  form.set("persona_id", personaId);
  form.set("owner_name", ownerName);
  form.set("file", file);
  return apiFetch<ZipUploadResult>("/api/v1/integrations/zip/upload", {
    method: "POST",
    body: form,
  });
}

export async function listConversationsApi(
  personaId: string,
): Promise<WarehouseConversationSummary[]> {
  const res = await apiFetch<{
    persona_id: string;
    conversations: Array<{
      platform: Platform;
      conversation_id: string;
      message_count: number;
      is_selected: boolean;
      first_message_at: string | null;
      last_message_at: string | null;
    }>;
  }>(`/api/v1/integrations/conversations?persona_id=${encodeURIComponent(personaId)}`);

  return res.conversations.map((c) => ({
    platform: c.platform === ("facebook" as Platform) ? "messenger" : c.platform,
    conversation_id: c.conversation_id,
    participant_name: c.conversation_id,
    message_count: c.message_count,
    is_selected: c.is_selected,
    first_message_at: c.first_message_at,
    last_message_at: c.last_message_at,
    preview_text: `${c.message_count} cleaned messages in data_warehouse`,
  }));
}

export async function updateSelectionApi(
  personaId: string,
  conversationIds: string[],
  isSelected: boolean,
): Promise<{ updated_messages: number; is_selected: boolean }> {
  return apiFetch<{ updated_messages: number; is_selected: boolean }>(
    "/api/v1/integrations/conversations/selection",
    {
      method: "PATCH",
      body: JSON.stringify({
        persona_id: personaId,
        conversation_ids: conversationIds,
        is_selected: isSelected,
      }),
    },
  );
}

export async function indexRagApi(
  personaId: string,
): Promise<BackendRagIndexResult> {
  return apiFetch<BackendRagIndexResult>("/api/v1/integrations/rag/index", {
    method: "POST",
    body: JSON.stringify({ persona_id: personaId }),
  });
}

/** Stream live backend reply via `generate-reply` OR mock RAGWebSocketBridge frames. */
export async function* streamPlayground(
  incomingText: string,
  script: DarijaScript,
  options?: { personaId?: string; forceEscalate?: boolean },
): AsyncGenerator<StreamEvent> {
  if (!USE_MOCKS && options?.personaId) {
    try {
      const resp = await apiFetch<GenerateReplyResponse>(
        `/api/v1/agents/${encodeURIComponent(options.personaId)}/generate-reply`,
        {
          method: "POST",
          body: JSON.stringify({
            message: incomingText,
            mode: "playground",
            metadata: { script, platform: "playground" },
          }),
        },
      );
      if (resp.escalated) {
        yield {
          type: "escalate",
          request_id: resp.request_id,
          reason: resp.escalation_reason ?? "Escalated by RAG",
          confidence: resp.confidence_score ?? 0,
          suggested_draft: null,
        };
        return;
      }
      for (let i = 0; i < resp.messages_to_send.length; i++) {
        yield {
          type: "message_part",
          request_id: resp.request_id,
          text: resp.messages_to_send[i] ?? "",
          part_index: i,
        };
      }
      yield {
        type: "done",
        request_id: resp.request_id,
        tokens_used: resp.tokens_used,
        confidence: resp.confidence_score,
      };
      return;
    } catch (err) {
      yield {
        type: "error",
        request_id: `err-${Date.now()}`,
        code: err instanceof ApiError ? `HTTP_${err.status}` : "NETWORK_ERROR",
        message: err instanceof Error ? err.message : "Request failed",
      };
      return;
    }
  }

  yield* simulatePlaygroundStream(incomingText, script, options);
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
