/**
 * Strict TypeScript mirror of Kifi's backend Pydantic v2 schemas, PostgreSQL
 * composite keys, and RAG WebSocket event protocol.
 *
 * Active platforms: telegram, instagram, messenger, whatsapp.
 */

export type Platform = "telegram" | "instagram" | "messenger" | "whatsapp";

export type AuthProvider = "local" | "google" | "meta";

export type PersonaStatus = "pending" | "indexing" | "ready" | "failed";

export type BehavioralRuleType = "negative_constraint" | "hardcoded_rule";

export type DarijaScript = "arabizi" | "arabic";

export type ContactStatus = "active" | "paused_manual" | "paused_until";

export type EffectiveBlockReason =
  | "active"
  | "global_paused"
  | "platform_paused"
  | "contact_paused_manual"
  | "contact_paused_until";

export type ConnectionHealth =
  | "connected"
  | "pending_setup"
  | "action_required"
  | "disconnected"
  | "window_warning";

export type EscalationStatus = "pending" | "editing" | "resolved";

export type EscalationActionType = "approve" | "edit" | "take_over";

export interface UserProfile {
  id: string;
  email: string | null;
  name: string;
  auth_provider: AuthProvider;
  g_balance: number;
  is_premium: boolean;
  is_active: boolean;
  telegram_chat_id: number | null;
  telegram_username: string | null;
  global_auto_reply_paused: boolean;
}

export interface BehavioralRule {
  id: string;
  persona_id: string;
  rule_type: BehavioralRuleType;
  content: string;
  priority: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgentVerificationResult {
  passed: boolean;
  status: "ready" | "failed";
  failures: string[];
  indexed_examples: number;
  checked_at: string;
}

export interface Persona {
  id: string;
  user_id: string;
  name: string;
  description: string | null;
  script_preference: DarijaScript;
  status: PersonaStatus;
  limit_balance: number;
  consumption: number;
  is_active: boolean;
  indexed_examples: number;
  sample_phrases: string[];
  privacy_guard: {
    hide_phone_numbers: boolean;
    hide_ccp_rib: boolean;
    hide_addresses: boolean;
    hide_passwords: boolean;
  };
  verification: AgentVerificationResult | null;
  created_at: string;
  updated_at: string;
  behavioral_rules: BehavioralRule[];
}

export interface WarehouseConversationSummary {
  platform: Platform;
  conversation_id: string;
  participant_name: string;
  message_count: number;
  is_selected: boolean;
  first_message_at: string | null;
  last_message_at: string | null;
  preview_text: string;
}

export interface ZipUploadResult {
  platform: Platform;
  persona_id: string;
  account_id: string;
  conversations_saved: number;
  messages_saved: number;
  warnings: string[];
}

export interface TelegramSendCodeResponse {
  challenge_id: string;
  status: string;
  delivery_type: string | null;
  next_type: string | null;
  timeout: number | null;
}

export interface TelegramCancelCodeResponse {
  status: string;
  cancelled: boolean;
}

export interface TelegramUserInfo {
  id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  phone: string | null;
}

export interface TelegramVerifyResponse {
  status: string;
  challenge_id: string | null;
  account: TelegramUserInfo | null;
}

export interface TelegramDialogItem {
  chat_id: number;
  name: string;
  is_group: boolean;
  is_user: boolean;
  unread_count: number;
}

export interface TelegramIngestResult {
  conversations_saved: number;
  messages_saved: number;
  warnings: string[];
}

/** Composite identity strictly matching (workspace_id, platform, contact_id). */
export interface ContactKey {
  workspace_id: string;
  platform: Platform;
  contact_id: string;
}

export interface ContactRecord {
  workspace_id: string;
  platform: Platform;
  contact_id: string;
  /** WhatsApp Business-Scoped User ID (when omitted, phone wa_id is used). */
  wa_id: string | null;
  display_name: string;
  handle: string | null;
  status: ContactStatus;
  paused_until: string | null;
  last_message_preview: string;
  last_message_at: string;
}

export interface EffectiveReplyDecision {
  allowed: boolean;
  reason: EffectiveBlockReason;
  saved_contact_status: ContactStatus;
}

export interface AutoReplyOverview {
  workspace_id: string;
  global_paused: boolean;
  platform_paused: Record<Platform, boolean>;
  contacts: ContactRecord[];
}

export interface EscalationRecord {
  id: string;
  workspace_id: string;
  persona_id: string | null;
  platform: Platform;
  account_id: string;
  contact_id: string;
  contact_name: string;
  incoming_messages: string[];
  reason: string;
  confidence: number;
  suggested_draft: string | null;
  status: EscalationStatus;
  resolved_action: EscalationActionType | null;
  custom_reply_text: string | null;
  auto_reply_decided: boolean;
  auto_reply_keep: boolean | null;
  created_at: string;
  resolved_at: string | null;
}

export interface PlatformOnboardingSpec {
  platform: Platform;
  mode: string;
  display_name: string;
  recommended: boolean;
  availability?: "active" | "deferred_preview";
  account_requirement: string;
  setup_steps: string[];
  known_limits: string[];
  note_for_launch: string | null;
}

export interface TelegramBotLinkResponse {
  linked: boolean;
  telegram_username: string | null;
  expires_at: string;
  escalation_bot_username: string | null;
  escalation_bot_url: string | null;
  business_bot_username: string | null;
  business_bot_url: string | null;
}

export interface TelegramBotStatusResponse {
  linked: boolean;
  telegram_chat_id: number | null;
  telegram_username: string | null;
  escalation_bot_username: string | null;
  business_bot_username: string | null;
  business_connected: boolean;
  business_can_reply: boolean;
  business_connection_id: string | null;
  extra_rights_warning: string[];
}

export interface TelegramBotUnlinkResponse {
  linked: boolean;
}

export interface ChannelConnection {
  id: string;
  platform: Platform;
  mode: string;
  account_label: string;
  external_id: string;
  status: ConnectionHealth;
  status_detail: string;
  messages_today: number;
  /** WhatsApp monthly service message usage (1,000 free/mo/number since Oct 2026). */
  monthly_service_messages?: number;
  /** Telegram Business Bot permissions check (Bot API 9.0+ rights.can_reply). */
  rights_can_reply?: boolean;
  extra_rights_warning?: string[];
  window_warning?: boolean;
  last_event_at: string | null;
}

/** Discriminated union matching backend/rag_bridge/schemas.py StreamEvent. */
export type StreamEvent =
  | { type: "token"; request_id: string; chunk: string }
  | { type: "message_part"; request_id: string; text: string; part_index: number }
  | { type: "escalate"; request_id: string; reason: string; confidence: number; suggested_draft?: string | null }
  | { type: "error"; request_id: string; code: string; message: string }
  | { type: "done"; request_id: string; tokens_used: number; confidence: number | null };

export interface GenerateReplyResponse {
  persona_id: string;
  request_id: string;
  confidence_score: number | null;
  escalated: boolean;
  escalation_reason: string | null;
  messages_to_send: string[];
  tokens_used: number;
}

export interface ApiKeyItem {
  id: string;
  label: string;
  persona_id: string;
  persona_name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  requests_30d: number;
  revoked: boolean;
}

export interface GroupDigestItem {
  id: string;
  group_name: string;
  platform: Platform;
  messages_scanned: number;
  noise_filtered: number;
  generated_at: string;
  bullets: {
    text: string;
    source_tag: string;
    participants: string[];
  }[];
}

export interface BillingPlan {
  id: string;
  name: string;
  price_dzd: number;
  cadence: "monthly";
  tagline: string;
  highlights: string[];
  recommended?: boolean;
}

export interface LedgerEntry {
  id: string;
  date: string;
  label: string;
  amount_dzd: number;
  kind: "topup" | "usage" | "plan";
  status: "paid" | "pending";
  provider: "Chargily Pay V2" | "Internal";
}

export interface WorkspaceSnapshot {
  user: UserProfile;
  personas: Persona[];
  channels: ChannelConnection[];
  escalation_bot: {
    linked: boolean;
    telegram_username: string | null;
    telegram_chat_id: number | null;
    bot_handle: string;
    business_bot_handle?: string;
    business_connected?: boolean;
    business_can_reply?: boolean;
    business_connection_id?: string | null;
    extra_rights_warning?: string[];
    link_url?: string | null;
    link_expires_at?: string | null;
    live_api_available?: boolean;
  };
  overview: AutoReplyOverview;
  escalations: EscalationRecord[];
  conversations: WarehouseConversationSummary[];
  api_keys: ApiKeyItem[];
  digests: GroupDigestItem[];
  ledger: LedgerEntry[];
}
