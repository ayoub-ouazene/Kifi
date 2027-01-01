"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { createInitialWorkspaceSnapshot } from "./api/mock-data";
import type {
  BehavioralRule,
  BehavioralRuleType,
  ContactKey,
  DarijaScript,
  EscalationActionType,
  Persona,
  Platform,
  WorkspaceSnapshot,
} from "./api/types";

interface WorkspaceContextValue {
  data: WorkspaceSnapshot;
  activePersonaId: string;
  setActivePersonaId: (id: string) => void;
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
  }) => Persona;
  updatePersona: (
    id: string,
    patch: Partial<
      Pick<
        Persona,
        "name" | "description" | "script_preference" | "limit_balance" | "is_active" | "privacy_guard"
      >
    >,
  ) => void;
  deletePersona: (id: string) => void;
  addBehavioralRule: (
    personaId: string,
    ruleType: BehavioralRuleType,
    content: string,
  ) => void;
  toggleBehavioralRule: (personaId: string, ruleId: string) => void;
  deleteBehavioralRule: (personaId: string, ruleId: string) => void;
  toggleConversationSelected: (conversationId: string) => void;
  addMockZipConversations: (platform: Platform, fileName: string, count: number) => void;
  indexSelectedConversations: () => { conversations: number; messages: number };
  createApiKey: (label: string, personaId: string) => { secret: string };
  revokeApiKey: (keyId: string) => void;
  topUpWallet: (amountDzd: number) => void;
  toggleEscalationBotLinked: () => void;
  completeChannelAction: (channelId: string) => void;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<WorkspaceSnapshot>(() =>
    createInitialWorkspaceSnapshot(),
  );
  const [activePersonaId, setActivePersonaId] = useState<string>(
    "per-ayoub-arabizi",
  );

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
    (input: {
      name: string;
      description: string;
      script_preference: DarijaScript;
      limit_balance: number;
    }): Persona => {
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
    (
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

  const deletePersona = useCallback((id: string) => {
    setData((prev) => ({
      ...prev,
      personas: prev.personas.filter((p) => p.id !== id),
    }));
  }, []);

  const addBehavioralRule = useCallback(
    (personaId: string, ruleType: BehavioralRuleType, content: string) => {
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

  const toggleBehavioralRule = useCallback((personaId: string, ruleId: string) => {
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
  }, []);

  const deleteBehavioralRule = useCallback((personaId: string, ruleId: string) => {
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
  }, []);

  const toggleConversationSelected = useCallback((conversationId: string) => {
    setData((prev) => ({
      ...prev,
      conversations: prev.conversations.map((c) =>
        c.conversation_id === conversationId
          ? { ...c, is_selected: !c.is_selected }
          : c,
      ),
    }));
  }, []);

  const addMockZipConversations = useCallback(
    (platform: Platform, fileName: string, count: number) => {
      const nowIso = new Date().toISOString();
      const label = fileName.replace(/\.zip$/i, "").slice(0, 28) || "Archive import";
      setData((prev) => ({
        ...prev,
        conversations: [
          {
            platform,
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
    },
    [],
  );

  const indexSelectedConversations = useCallback(() => {
    const selected = data.conversations.filter(
      (c) => c.is_selected && c.message_count >= 100,
    );
    const messages = selected.reduce((sum, c) => sum + c.message_count, 0);
    return { conversations: selected.length, messages };
  }, [data.conversations]);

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
      activePersonaId,
      setActivePersonaId,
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
      deleteBehavioralRule,
      toggleConversationSelected,
      addMockZipConversations,
      indexSelectedConversations,
      createApiKey,
      revokeApiKey,
      topUpWallet,
      toggleEscalationBotLinked,
      completeChannelAction,
    }),
    [
      data,
      activePersonaId,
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
      deleteBehavioralRule,
      toggleConversationSelected,
      addMockZipConversations,
      indexSelectedConversations,
      createApiKey,
      revokeApiKey,
      topUpWallet,
      toggleEscalationBotLinked,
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
