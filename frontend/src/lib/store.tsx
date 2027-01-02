"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import {
  ApiError,
  USE_MOCKS,
  createPersonaApi,
  createRuleApi,
  createTelegramBotLinkApi,
  deletePersonaApi,
  deleteRuleApi,
  getMeApi,
  getTelegramBotStatusApi,
  indexRagApi,
  listConversationsApi,
  listPersonasApi,
  logoutApi,
  unlinkTelegramBotApi,
  updatePersonaApi,
  updateRuleApi,
  updateSelectionApi,
  uploadZipApi,
  type BackendRagIndexResult,
} from "./api/client";
import { createInitialWorkspaceSnapshot } from "./api/mock-data";
import type {
  BehavioralRule,
  BehavioralRuleType,
  ContactKey,
  DarijaScript,
  EscalationActionType,
  Persona,
  PersonaStatus,
  Platform,
  TelegramBotLinkResponse,
  TelegramBotStatusResponse,
  WorkspaceSnapshot,
} from "./api/types";

interface WorkspaceContextValue {
  data: WorkspaceSnapshot;
  loading: boolean;
  authRequired: boolean;
  apiError: string | null;
  activePersonaId: string;
  setActivePersonaId: (id: string) => void;
  refreshWorkspace: () => Promise<void>;
  logout: () => Promise<void>;
  setGlobalPaused: (paused: boolean) => void;
  setPlatformPaused: (platform: Platform, paused: boolean) => void;
  toggleContactPaused: (key: ContactKey) => void;
  resolveEscalation: (
    id: string,
    action: EscalationActionType,
    customReplyText?: string,
  ) => void;
  decideEscalationAutoReply: (id: string, keepAutoReply: boolean) => void;
  createPersona: (input: {
    name: string;
    description: string;
    script_preference: DarijaScript;
    limit_balance: number;
  }) => Promise<Persona>;
  updatePersona: (
    id: string,
    patch: Partial<
      Pick<
        Persona,
        "name" | "description" | "script_preference" | "limit_balance" | "is_active" | "privacy_guard"
      >
    >,
  ) => Promise<void>;
  deletePersona: (id: string) => Promise<void>;
  addBehavioralRule: (
    personaId: string,
    ruleType: BehavioralRuleType,
    content: string,
  ) => Promise<void>;
  toggleBehavioralRule: (personaId: string, ruleId: string) => Promise<void>;
  updateBehavioralRule: (
    personaId: string,
    ruleId: string,
    patch: Partial<Pick<BehavioralRule, "content" | "priority" | "is_active">>,
  ) => Promise<void>;
  reorderBehavioralRules: (
    personaId: string,
    orderedRuleIds: string[],
  ) => Promise<void>;
  deleteBehavioralRule: (personaId: string, ruleId: string) => Promise<void>;
  toggleConversationSelected: (conversationId: string) => Promise<void>;
  uploadZipFile: (
    personaId: string,
    ownerName: string,
    file: File,
    fallbackPlatform?: Platform,
  ) => Promise<{
    conversations_saved: number;
    messages_saved: number;
    warnings: string[];
  }>;
  indexSelectedConversations: () => Promise<{
    conversations: number;
    messages: number;
    chunks_created?: number;
    vectors_upserted?: number;
    persona_status?: string | null;
    warnings?: string[];
  }>;
  createApiKey: (label: string, personaId: string) => { secret: string };
  revokeApiKey: (keyId: string) => void;
  topUpWallet: (amountDzd: number) => void;
  toggleEscalationBotLinked: () => void;
  generateTelegramBotLink: () => Promise<TelegramBotLinkResponse | null>;
  refreshTelegramBotStatus: () => Promise<TelegramBotStatusResponse | null>;
  unlinkTelegramBot: () => Promise<void>;
  completeChannelAction: (channelId: string) => void;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

function applyTelegramBotStatus(
  prev: WorkspaceSnapshot,
  status: TelegramBotStatusResponse,
): WorkspaceSnapshot {
  return {
    ...prev,
    user: {
      ...prev.user,
      telegram_chat_id: status.telegram_chat_id,
      telegram_username: status.telegram_username,
    },
    escalation_bot: {
      ...prev.escalation_bot,
      linked: status.linked,
      telegram_chat_id: status.telegram_chat_id,
      telegram_username: status.telegram_username,
      bot_handle: status.escalation_bot_username || prev.escalation_bot.bot_handle,
      business_bot_handle:
        status.business_bot_username ||
        prev.escalation_bot.business_bot_handle ||
        "kifi_reply_bot",
      business_connected: status.business_connected,
      business_can_reply: status.business_can_reply,
      business_connection_id: status.business_connection_id,
      extra_rights_warning: status.extra_rights_warning,
      live_api_available: true,
    },
  };
}

function createEmptyLiveSnapshot(): WorkspaceSnapshot {
  const seed = createInitialWorkspaceSnapshot();
  return {
    user: {
      ...seed.user,
      id: "",
      email: null,
      name: "",
      g_balance: 0,
      is_premium: false,
      telegram_chat_id: null,
      telegram_username: null,
      global_auto_reply_paused: false,
    },
    personas: [],
    conversations: [],
    channels: [],
    escalation_bot: {
      ...seed.escalation_bot,
      linked: false,
      telegram_username: null,
      telegram_chat_id: null,
      business_bot_handle:
        seed.escalation_bot.business_bot_handle ||
        process.env.NEXT_PUBLIC_TELEGRAM_BUSINESS_BOT_USERNAME ||
        "kifi_reply_bot",
      business_connected: false,
      business_can_reply: false,
      business_connection_id: null,
      extra_rights_warning: [],
      link_url: null,
      link_expires_at: null,
      live_api_available: true,
    },
    overview: {
      workspace_id: "",
      global_paused: false,
      platform_paused: {
        telegram: false,
        instagram: false,
        messenger: false,
        whatsapp: false,
      },
      contacts: [],
    },
    escalations: [],
    api_keys: [],
    digests: [],
    ledger: [],
  };
}

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<WorkspaceSnapshot>(() =>
    USE_MOCKS ? createInitialWorkspaceSnapshot() : createEmptyLiveSnapshot(),
  );
  const [loading, setLoading] = useState<boolean>(!USE_MOCKS);
  const [authRequired, setAuthRequired] = useState<boolean>(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [activePersonaId, setActivePersonaId] = useState<string>(
    USE_MOCKS ? "per-ayoub-arabizi" : "",
  );

  const refreshWorkspace = useCallback(async () => {
    if (USE_MOCKS) return;
    setLoading(true);
    setApiError(null);
    try {
      const [user, personas, botStatus] = await Promise.all([
        getMeApi(),
        listPersonasApi(),
        getTelegramBotStatusApi()
          .then((res) => ({ available: true as const, data: res }))
          .catch(() => ({ available: false as const, data: null })),
      ]);
      const chosenId = personas[0]?.id ?? "";
      const conversations = chosenId
        ? await listConversationsApi(chosenId).catch(() => [])
        : [];

      setData((prev) => {
        const base: WorkspaceSnapshot = {
          ...prev,
          user,
          personas,
          conversations,
          overview: { ...prev.overview, workspace_id: user.id },
          escalation_bot: {
            ...prev.escalation_bot,
            linked: user.telegram_chat_id !== null,
            telegram_chat_id: user.telegram_chat_id,
            telegram_username: user.telegram_username,
            live_api_available: botStatus.available,
          },
        };
        return botStatus.data ? applyTelegramBotStatus(base, botStatus.data) : base;
      });
      setActivePersonaId((curr) =>
        curr && personas.some((p) => p.id === curr) ? curr : chosenId,
      );
      setAuthRequired(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuthRequired(true);
        setApiError("Please sign in to access your workspace.");
      } else {
        setApiError(
          err instanceof Error
            ? err.message
            : "Could not reach backend API.",
        );
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!USE_MOCKS) {
      void refreshWorkspace();
    }
  }, [refreshWorkspace]);

  useEffect(() => {
    if (USE_MOCKS || !activePersonaId || authRequired) return;
    let active = true;
    listConversationsApi(activePersonaId)
      .then((conversations) => {
        if (active) {
          setData((prev) => ({ ...prev, conversations }));
        }
      })
      .catch(() => {
        // Keep current conversations on transient fetch error.
      });
    return () => {
      active = false;
    };
  }, [activePersonaId, authRequired]);

  const logout = useCallback(async () => {
    if (!USE_MOCKS) {
      await logoutApi();
      setAuthRequired(true);
      setData(createEmptyLiveSnapshot());
      setActivePersonaId("");
    }
  }, []);

  const setGlobalPaused = useCallback((paused: boolean) => {
    setData((prev) => ({
      ...prev,
      user: { ...prev.user, global_auto_reply_paused: paused },
      overview: { ...prev.overview, global_paused: paused },
    }));
  }, []);

  const setPlatformPaused = useCallback((platform: Platform, paused: boolean) => {
    setData((prev) => ({
      ...prev,
      overview: {
        ...prev.overview,
        platform_paused: { ...prev.overview.platform_paused, [platform]: paused },
      },
    }));
  }, []);

  const toggleContactPaused = useCallback((key: ContactKey) => {
    setData((prev) => ({
      ...prev,
      overview: {
        ...prev.overview,
        contacts: prev.overview.contacts.map((c) => {
          if (
            c.workspace_id === key.workspace_id &&
            c.platform === key.platform &&
            c.contact_id === key.contact_id
          ) {
            const isPaused =
              c.status === "paused_manual" ||
              (c.status === "paused_until" &&
                c.paused_until !== null &&
                new Date(c.paused_until).getTime() > Date.now());
            return {
              ...c,
              status: isPaused ? "active" : "paused_manual",
              paused_until: null,
            };
          }
          return c;
        }),
      },
    }));
  }, []);

  const resolveEscalation = useCallback(
    (id: string, action: EscalationActionType, customReplyText?: string) => {
      setData((prev) => {
        const target = prev.escalations.find((e) => e.id === id);
        if (!target || target.status === "resolved") return prev;

        const nowIso = new Date().toISOString();
        const updatedContacts =
          action === "take_over"
            ? prev.overview.contacts.map((c) =>
                c.workspace_id === target.workspace_id &&
                c.platform === target.platform &&
                c.contact_id === target.contact_id
                  ? { ...c, status: "paused_manual" as const, paused_until: null }
                  : c,
              )
            : prev.overview.contacts;

        return {
          ...prev,
          overview: { ...prev.overview, contacts: updatedContacts },
          escalations: prev.escalations.map((e) =>
            e.id === id
              ? {
                  ...e,
                  status: "resolved",
                  resolved_action: action,
                  custom_reply_text: customReplyText ?? null,
                  resolved_at: nowIso,
                  auto_reply_decided: action === "take_over",
                  auto_reply_keep: action === "take_over" ? false : null,
                }
              : e,
          ),
        };
      });
    },
    [],
  );

  const decideEscalationAutoReply = useCallback(
    (id: string, keepAutoReply: boolean) => {
      setData((prev) => {
        const target = prev.escalations.find((e) => e.id === id);
        if (!target || target.auto_reply_decided) return prev;
        return {
          ...prev,
          overview: {
            ...prev.overview,
            contacts: prev.overview.contacts.map((c) =>
              c.workspace_id === target.workspace_id &&
              c.platform === target.platform &&
              c.contact_id === target.contact_id
                ? {
                    ...c,
                    status: keepAutoReply ? "active" : "paused_manual",
                    paused_until: null,
                  }
                : c,
            ),
          },
          escalations: prev.escalations.map((e) =>
            e.id === id
              ? { ...e, auto_reply_decided: true, auto_reply_keep: keepAutoReply }
              : e,
          ),
        };
      });
    },
    [],
  );

  const createPersona = useCallback(
    async (input: {
      name: string;
      description: string;
      script_preference: DarijaScript;
      limit_balance: number;
    }): Promise<Persona> => {
      if (!USE_MOCKS) {
        const created = await createPersonaApi({
          name: input.name.trim(),
          description: input.description.trim() || null,
          limit_balance: input.limit_balance,
        });
        const merged: Persona = {
          ...created,
          script_preference: input.script_preference,
        };
        setData((prev) => ({ ...prev, personas: [merged, ...prev.personas] }));
        setActivePersonaId(merged.id);
        return merged;
      }

      const nowIso = new Date().toISOString();
      const created: Persona = {
        id: `per-${Date.now()}`,
        user_id: data.user.id,
        name: input.name.trim(),
        description: input.description.trim() || null,
        script_preference: input.script_preference,
        status: "pending",
        limit_balance: input.limit_balance,
        consumption: 0,
        is_active: true,
        indexed_examples: 0,
        sample_phrases: [],
        privacy_guard: {
          hide_phone_numbers: true,
          hide_ccp_rib: true,
          hide_addresses: true,
          hide_passwords: true,
        },
        verification: null,
        created_at: nowIso,
        updated_at: nowIso,
        behavioral_rules: [],
      };
      setData((prev) => ({ ...prev, personas: [created, ...prev.personas] }));
      setActivePersonaId(created.id);
      return created;
    },
    [data.user.id],
  );

  const updatePersona = useCallback(
    async (
      id: string,
      patch: Partial<
        Pick<
          Persona,
          | "name"
          | "description"
          | "script_preference"
          | "limit_balance"
          | "is_active"
          | "privacy_guard"
        >
      >,
    ) => {
      if (!USE_MOCKS) {
        const backendPatch: Partial<{
          name: string;
          description: string | null;
          limit_balance: number;
          is_active: boolean;
        }> = {};
        if (patch.name !== undefined) backendPatch.name = patch.name;
        if (patch.description !== undefined)
          backendPatch.description = patch.description;
        if (patch.limit_balance !== undefined)
          backendPatch.limit_balance = patch.limit_balance;
        if (patch.is_active !== undefined)
          backendPatch.is_active = patch.is_active;

        const updated =
          Object.keys(backendPatch).length > 0
            ? await updatePersonaApi(id, backendPatch)
            : null;
        setData((prev) => ({
          ...prev,
          personas: prev.personas.map((p) =>
            p.id === id
              ? {
                  ...(updated ?? p),
                  script_preference: patch.script_preference ?? p.script_preference,
                  privacy_guard: patch.privacy_guard ?? p.privacy_guard,
                  verification: p.verification,
                }
              : p,
          ),
        }));
        return;
      }

      const nowIso = new Date().toISOString();
      setData((prev) => ({
        ...prev,
        personas: prev.personas.map((p) =>
          p.id === id ? { ...p, ...patch, updated_at: nowIso } : p,
        ),
      }));
    },
    [],
  );

  const deletePersona = useCallback(async (id: string) => {
    if (!USE_MOCKS) {
      await deletePersonaApi(id);
    }
    setData((prev) => ({
      ...prev,
      personas: prev.personas.filter((p) => p.id !== id),
    }));
  }, []);

  const addBehavioralRule = useCallback(
    async (personaId: string, ruleType: BehavioralRuleType, content: string) => {
      if (!USE_MOCKS) {
        const created = await createRuleApi(personaId, ruleType, content.trim());
        setData((prev) => ({
          ...prev,
          personas: prev.personas.map((p) =>
            p.id === personaId
              ? { ...p, behavioral_rules: [...p.behavioral_rules, created] }
              : p,
          ),
        }));
        return;
      }

      const nowIso = new Date().toISOString();
      const newRule: BehavioralRule = {
        id: `rule-${Date.now()}`,
        persona_id: personaId,
        rule_type: ruleType,
        content: content.trim(),
        priority: 10,
        is_active: true,
        created_at: nowIso,
        updated_at: nowIso,
      };
      setData((prev) => ({
        ...prev,
        personas: prev.personas.map((p) =>
          p.id === personaId
            ? { ...p, behavioral_rules: [...p.behavioral_rules, newRule] }
            : p,
        ),
      }));
    },
    [],
  );

  const toggleBehavioralRule = useCallback(
    async (personaId: string, ruleId: string) => {
      if (!USE_MOCKS) {
        const persona = data.personas.find((p) => p.id === personaId);
        const rule = persona?.behavioral_rules.find((r) => r.id === ruleId);
        if (!rule) return;
        const updated = await updateRuleApi(personaId, ruleId, {
          is_active: !rule.is_active,
        });
        setData((prev) => ({
          ...prev,
          personas: prev.personas.map((p) =>
            p.id === personaId
              ? {
                  ...p,
                  behavioral_rules: p.behavioral_rules.map((r) =>
                    r.id === ruleId ? updated : r,
                  ),
                }
              : p,
          ),
        }));
        return;
      }

      setData((prev) => ({
        ...prev,
        personas: prev.personas.map((p) =>
          p.id === personaId
            ? {
                ...p,
                behavioral_rules: p.behavioral_rules.map((r) =>
                  r.id === ruleId ? { ...r, is_active: !r.is_active } : r,
                ),
              }
            : p,
        ),
      }));
    },
    [data.personas],
  );

  const updateBehavioralRule = useCallback(
    async (
      personaId: string,
      ruleId: string,
      patch: Partial<Pick<BehavioralRule, "content" | "priority" | "is_active">>,
    ) => {
      if (!USE_MOCKS) {
        const updated = await updateRuleApi(personaId, ruleId, patch);
        setData((prev) => ({
          ...prev,
          personas: prev.personas.map((p) =>
            p.id === personaId
              ? {
                  ...p,
                  behavioral_rules: p.behavioral_rules
                    .map((r) => (r.id === ruleId ? updated : r))
                    .sort((a, b) => a.priority - b.priority),
                }
              : p,
          ),
        }));
        return;
      }
      const nowIso = new Date().toISOString();
      setData((prev) => ({
        ...prev,
        personas: prev.personas.map((p) =>
          p.id === personaId
            ? {
                ...p,
                behavioral_rules: p.behavioral_rules
                  .map((r) =>
                    r.id === ruleId ? { ...r, ...patch, updated_at: nowIso } : r,
                  )
                  .sort((a, b) => a.priority - b.priority),
              }
            : p,
        ),
      }));
    },
    [],
  );

  const reorderBehavioralRules = useCallback(
    async (personaId: string, orderedRuleIds: string[]) => {
      const persona = data.personas.find((p) => p.id === personaId);
      if (!persona) return;
      const priorityById = new Map(orderedRuleIds.map((id, idx) => [id, idx]));

      if (!USE_MOCKS) {
        const changed = persona.behavioral_rules.filter(
          (r) => priorityById.has(r.id) && priorityById.get(r.id) !== r.priority,
        );
        const updatedRows = await Promise.all(
          changed.map((r) =>
            updateRuleApi(personaId, r.id, {
              priority: priorityById.get(r.id)!,
            }),
          ),
        );
        const updatedById = new Map(updatedRows.map((u) => [u.id, u]));
        setData((prev) => ({
          ...prev,
          personas: prev.personas.map((p) =>
            p.id === personaId
              ? {
                  ...p,
                  behavioral_rules: p.behavioral_rules
                    .map((r) => updatedById.get(r.id) ?? r)
                    .sort((a, b) => a.priority - b.priority),
                }
              : p,
          ),
        }));
        return;
      }

      setData((prev) => ({
        ...prev,
        personas: prev.personas.map((p) =>
          p.id === personaId
            ? {
                ...p,
                behavioral_rules: p.behavioral_rules
                  .map((r) => ({
                    ...r,
                    priority: priorityById.get(r.id) ?? r.priority,
                  }))
                  .sort((a, b) => a.priority - b.priority),
              }
            : p,
        ),
      }));
    },
    [data.personas],
  );

  const deleteBehavioralRule = useCallback(
    async (personaId: string, ruleId: string) => {
      if (!USE_MOCKS) {
        await deleteRuleApi(personaId, ruleId);
      }
      setData((prev) => ({
        ...prev,
        personas: prev.personas.map((p) =>
          p.id === personaId
            ? {
                ...p,
                behavioral_rules: p.behavioral_rules.filter((r) => r.id !== ruleId),
              }
            : p,
        ),
      }));
    },
    [],
  );

  const toggleConversationSelected = useCallback(
    async (conversationId: string) => {
      const target = data.conversations.find(
        (c) => c.conversation_id === conversationId,
      );
      if (!target) return;
      const nextSelected = !target.is_selected;

      if (!USE_MOCKS && activePersonaId) {
        await updateSelectionApi(activePersonaId, [conversationId], nextSelected);
      }

      setData((prev) => ({
        ...prev,
        conversations: prev.conversations.map((c) =>
          c.conversation_id === conversationId
            ? { ...c, is_selected: nextSelected }
            : c,
        ),
      }));
    },
    [activePersonaId, data.conversations],
  );

  const uploadZipFile = useCallback(
    async (
      personaId: string,
      ownerName: string,
      file: File,
      fallbackPlatform: Platform = "telegram",
    ) => {
      if (!USE_MOCKS) {
        const res = await uploadZipApi(personaId, ownerName, file);
        const refreshed = await listConversationsApi(personaId);
        setData((prev) => ({ ...prev, conversations: refreshed }));
        return {
          conversations_saved: res.conversations_saved,
          messages_saved: res.messages_saved,
          warnings: res.warnings ?? [],
        };
      }

      const nowIso = new Date().toISOString();
      const label =
        file.name.replace(/\.zip$/i, "").slice(0, 28) || "Archive import";
      const count = file.size > 50_000 ? 284 : 76;
      setData((prev) => ({
        ...prev,
        conversations: [
          {
            platform: fallbackPlatform,
            conversation_id: `zip_${Date.now()}`,
            participant_name: `${label} (parsed)`,
            message_count: count,
            is_selected: count >= 100,
            first_message_at: nowIso,
            last_message_at: nowIso,
            preview_text:
              count >= 100
                ? "Cleaned and saved to data_warehouse — ready to index."
                : "Under 100 messages — currently filtered by clean_messages().",
          },
          ...prev.conversations,
        ],
      }));
      return {
        conversations_saved: count >= 100 ? 1 : 0,
        messages_saved: count >= 100 ? count : 0,
        warnings:
          count < 100
            ? [
                `Skipped '${label}' (${count} messages): minimum 100 messages required for style training.`,
              ]
            : [],
      };
    },
    [],
  );

  const indexSelectedConversations = useCallback(async () => {
    if (!USE_MOCKS && activePersonaId) {
      const res: BackendRagIndexResult = await indexRagApi(activePersonaId);
      let refreshedPersonas: Persona[] | null = null;
      try {
        refreshedPersonas = await listPersonasApi();
      } catch {
        refreshedPersonas = null;
      }
      setData((prev) => ({
        ...prev,
        personas: (refreshedPersonas ?? prev.personas).map((p) =>
          p.id === activePersonaId
            ? {
                ...p,
                status: (res.persona_status as PersonaStatus) ?? p.status,
                verification: res.verification ?? p.verification,
                indexed_examples:
                  res.verification?.indexed_examples ??
                  (res.chunks_created ?? p.indexed_examples),
              }
            : p,
        ),
      }));
      return {
        conversations: res.conversations_indexed,
        messages: res.messages_indexed,
        chunks_created: res.chunks_created,
        vectors_upserted: res.vectors_upserted,
        persona_status: res.persona_status,
        warnings: res.warnings,
      };
    }

    const selected = data.conversations.filter(
      (c) => c.is_selected && c.message_count >= 100,
    );
    const messages = selected.reduce((sum, c) => sum + c.message_count, 0);
    return { conversations: selected.length, messages };
  }, [activePersonaId, data.conversations]);

  const createApiKey = useCallback(
    (label: string, personaId: string) => {
      const persona = data.personas.find((p) => p.id === personaId);
      const randA = Math.random().toString(16).slice(2, 6);
      const randB = Math.random().toString(16).slice(2, 6);
      const secret = `kifi_live_${randA}${Math.random().toString(16).slice(2, 18)}${randB}`;
      setData((prev) => ({
        ...prev,
        api_keys: [
          {
            id: `key-${Date.now()}`,
            label: label.trim(),
            persona_id: personaId,
            persona_name: persona?.name ?? "Persona",
            prefix: `kifi_live_${randA}••••${randB}`,
            created_at: new Date().toISOString(),
            last_used_at: null,
            requests_30d: 0,
            revoked: false,
          },
          ...prev.api_keys,
        ],
      }));
      return { secret };
    },
    [data.personas],
  );

  const revokeApiKey = useCallback((keyId: string) => {
    setData((prev) => ({
      ...prev,
      api_keys: prev.api_keys.map((k) =>
        k.id === keyId ? { ...k, revoked: true } : k,
      ),
    }));
  }, []);

  const topUpWallet = useCallback((amountDzd: number) => {
    setData((prev) => ({
      ...prev,
      user: { ...prev.user, g_balance: prev.user.g_balance + amountDzd },
      ledger: [
        {
          id: `led-${Date.now()}`,
          date: new Date().toISOString(),
          label: "Wallet Top-up (Simulated Chargily Pay V2)",
          amount_dzd: amountDzd,
          kind: "topup",
          status: "paid",
          provider: "Chargily Pay V2",
        },
        ...prev.ledger,
      ],
    }));
  }, []);

  const toggleEscalationBotLinked = useCallback(() => {
    setData((prev) => ({
      ...prev,
      escalation_bot: {
        ...prev.escalation_bot,
        linked: !prev.escalation_bot.linked,
      },
    }));
  }, []);

  const generateTelegramBotLink =
    useCallback(async (): Promise<TelegramBotLinkResponse | null> => {
      if (USE_MOCKS) {
        const mockRes: TelegramBotLinkResponse = {
          linked: data.escalation_bot.linked,
          telegram_username: data.escalation_bot.telegram_username,
          expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
          escalation_bot_username: data.escalation_bot.bot_handle,
          escalation_bot_url: `https://t.me/${data.escalation_bot.bot_handle}?start=demo-token`,
          business_bot_username:
            data.escalation_bot.business_bot_handle || "kifi_reply_bot",
          business_bot_url: `https://t.me/${data.escalation_bot.business_bot_handle || "kifi_reply_bot"}`,
        };
        setData((prev) => ({
          ...prev,
          escalation_bot: {
            ...prev.escalation_bot,
            link_url: mockRes.escalation_bot_url,
            link_expires_at: mockRes.expires_at,
          },
        }));
        return mockRes;
      }
      try {
        const res = await createTelegramBotLinkApi();
        setData((prev) => ({
          ...prev,
          escalation_bot: {
            ...prev.escalation_bot,
            linked: res.linked,
            telegram_username: res.telegram_username,
            bot_handle:
              res.escalation_bot_username || prev.escalation_bot.bot_handle,
            business_bot_handle:
              res.business_bot_username ||
              prev.escalation_bot.business_bot_handle ||
              "kifi_reply_bot",
            link_url: res.escalation_bot_url,
            link_expires_at: res.expires_at,
            live_api_available: true,
          },
        }));
        return res;
      } catch (err) {
        if (err instanceof ApiError && (err.status === 404 || err.status === 501)) {
          setData((prev) => ({
            ...prev,
            escalation_bot: {
              ...prev.escalation_bot,
              live_api_available: false,
            },
          }));
          return null;
        }
        throw err;
      }
    }, [
      data.escalation_bot.bot_handle,
      data.escalation_bot.business_bot_handle,
      data.escalation_bot.linked,
      data.escalation_bot.telegram_username,
    ]);

  const refreshTelegramBotStatus =
    useCallback(async (): Promise<TelegramBotStatusResponse | null> => {
      if (USE_MOCKS) {
        return {
          linked: data.escalation_bot.linked,
          telegram_chat_id: data.escalation_bot.telegram_chat_id,
          telegram_username: data.escalation_bot.telegram_username,
          escalation_bot_username: data.escalation_bot.bot_handle,
          business_bot_username:
            data.escalation_bot.business_bot_handle || "kifi_reply_bot",
          business_connected: Boolean(data.escalation_bot.business_connected ?? true),
          business_can_reply: Boolean(data.escalation_bot.business_can_reply ?? true),
          business_connection_id:
            data.escalation_bot.business_connection_id ?? "bc_algiers_9f8a12",
          extra_rights_warning: data.escalation_bot.extra_rights_warning ?? [],
        };
      }
      try {
        const status = await getTelegramBotStatusApi();
        setData((prev) => applyTelegramBotStatus(prev, status));
        return status;
      } catch (err) {
        if (err instanceof ApiError && (err.status === 404 || err.status === 501)) {
          setData((prev) => ({
            ...prev,
            escalation_bot: {
              ...prev.escalation_bot,
              live_api_available: false,
            },
          }));
          return null;
        }
        throw err;
      }
    }, [data.escalation_bot]);

  const unlinkTelegramBot = useCallback(async () => {
    if (USE_MOCKS) {
      setData((prev) => ({
        ...prev,
        escalation_bot: {
          ...prev.escalation_bot,
          linked: false,
          telegram_chat_id: null,
          telegram_username: null,
          link_url: null,
          link_expires_at: null,
        },
      }));
      return;
    }
    await unlinkTelegramBotApi();
    setData((prev) => ({
      ...prev,
      user: {
        ...prev.user,
        telegram_chat_id: null,
        telegram_username: null,
      },
      escalation_bot: {
        ...prev.escalation_bot,
        linked: false,
        telegram_chat_id: null,
        telegram_username: null,
        link_url: null,
        link_expires_at: null,
        live_api_available: true,
      },
    }));
  }, []);

  const completeChannelAction = useCallback((channelId: string) => {
    setData((prev) => ({
      ...prev,
      channels: prev.channels.map((c) =>
        c.id === channelId
          ? {
              ...c,
              status: "connected",
              status_detail:
                c.platform === "instagram"
                  ? "Connected · mobile toggle confirmed · 24h reply window active"
                  : c.status_detail,
              window_warning: false,
            }
          : c,
      ),
    }));
  }, []);

  const value = useMemo<WorkspaceContextValue>(
    () => ({
      data,
      loading,
      authRequired,
      apiError,
      activePersonaId,
      setActivePersonaId,
      refreshWorkspace,
      logout,
      setGlobalPaused,
      setPlatformPaused,
      toggleContactPaused,
      resolveEscalation,
      decideEscalationAutoReply,
      createPersona,
      updatePersona,
      deletePersona,
      addBehavioralRule,
      toggleBehavioralRule,
      updateBehavioralRule,
      reorderBehavioralRules,
      deleteBehavioralRule,
      toggleConversationSelected,
      uploadZipFile,
      indexSelectedConversations,
      createApiKey,
      revokeApiKey,
      topUpWallet,
      toggleEscalationBotLinked,
      generateTelegramBotLink,
      refreshTelegramBotStatus,
      unlinkTelegramBot,
      completeChannelAction,
    }),
    [
      data,
      loading,
      authRequired,
      apiError,
      activePersonaId,
      refreshWorkspace,
      logout,
      setGlobalPaused,
      setPlatformPaused,
      toggleContactPaused,
      resolveEscalation,
      decideEscalationAutoReply,
      createPersona,
      updatePersona,
      deletePersona,
      addBehavioralRule,
      toggleBehavioralRule,
      updateBehavioralRule,
      reorderBehavioralRules,
      deleteBehavioralRule,
      toggleConversationSelected,
      uploadZipFile,
      indexSelectedConversations,
      createApiKey,
      revokeApiKey,
      topUpWallet,
      toggleEscalationBotLinked,
      generateTelegramBotLink,
      refreshTelegramBotStatus,
      unlinkTelegramBot,
      completeChannelAction,
    ],
  );

  return (
    <WorkspaceContext.Provider value={value}>
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace() {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error("useWorkspace must be used inside WorkspaceProvider");
  }
  return ctx;
}
