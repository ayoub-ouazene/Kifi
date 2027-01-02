"use client";

import { useCallback, useEffect, useState } from "react";
import {
  createPersonaRule,
  deletePersonaRule,
  getPersonaPrivacy,
  listPersonaRules,
  reorderPersonaRules,
  updatePersonaPrivacy,
  updatePersonaRule,
} from "./client";
import type {
  PersonaPrivacySettings,
  PersonaPrivacySettingsUpdate,
  PersonaRule,
  PersonaRuleCreate,
  PersonaRuleUpdate,
} from "./types";

export interface UsePersonaPrivacyResult {
  settings: PersonaPrivacySettings | null;
  loading: boolean;
  saving: boolean;
  error: string | null;
  reload: () => Promise<void>;
  save: (next: PersonaPrivacySettingsUpdate) => Promise<PersonaPrivacySettings>;
}

export function usePersonaPrivacy(
  personaId: string | null | undefined,
): UsePersonaPrivacyResult {
  const [settings, setSettings] = useState<PersonaPrivacySettings | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!personaId) {
      setSettings(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await getPersonaPrivacy(personaId);
      setSettings(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load privacy settings");
    } finally {
      setLoading(false);
    }
  }, [personaId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const save = useCallback(
    async (next: PersonaPrivacySettingsUpdate) => {
      if (!personaId) {
        throw new Error("No persona selected");
      }
      const previous = settings;
      if (previous) {
        setSettings({ ...previous, ...next });
      }
      setSaving(true);
      setError(null);
      try {
        const updated = await updatePersonaPrivacy(personaId, next);
        setSettings(updated);
        return updated;
      } catch (err) {
        setSettings(previous);
        const msg =
          err instanceof Error ? err.message : "Failed to save privacy settings";
        setError(msg);
        throw err;
      } finally {
        setSaving(false);
      }
    },
    [personaId, settings],
  );

  return { settings, loading, saving, error, reload, save };
}

export interface UsePersonaRulesResult {
  rules: PersonaRule[];
  loading: boolean;
  saving: boolean;
  error: string | null;
  reload: () => Promise<void>;
  addRule: (payload: PersonaRuleCreate) => Promise<PersonaRule>;
  editRule: (ruleId: string, patch: PersonaRuleUpdate) => Promise<PersonaRule>;
  removeRule: (ruleId: string) => Promise<void>;
  reorder: (ruleIds: string[]) => Promise<PersonaRule[]>;
}

export function usePersonaRules(
  personaId: string | null | undefined,
): UsePersonaRulesResult {
  const [rules, setRules] = useState<PersonaRule[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!personaId) {
      setRules([]);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await listPersonaRules(personaId);
      setRules(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load rules");
    } finally {
      setLoading(false);
    }
  }, [personaId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const addRule = useCallback(
    async (payload: PersonaRuleCreate) => {
      if (!personaId) throw new Error("No persona selected");
      setSaving(true);
      setError(null);
      try {
        const created = await createPersonaRule(personaId, payload);
        setRules((prev) =>
          [...prev, created].sort((a, b) => a.position - b.position),
        );
        return created;
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to add rule";
        setError(msg);
        throw err;
      } finally {
        setSaving(false);
      }
    },
    [personaId],
  );

  const editRule = useCallback(
    async (ruleId: string, patch: PersonaRuleUpdate) => {
      if (!personaId) throw new Error("No persona selected");
      const previous = rules;
      setRules((prev) =>
        prev.map((r) => (r.id === ruleId ? { ...r, ...patch } : r)),
      );
      setSaving(true);
      setError(null);
      try {
        const updated = await updatePersonaRule(personaId, ruleId, patch);
        setRules((prev) =>
          prev
            .map((r) => (r.id === ruleId ? updated : r))
            .sort((a, b) => a.position - b.position),
        );
        return updated;
      } catch (err) {
        setRules(previous);
        const msg = err instanceof Error ? err.message : "Failed to update rule";
        setError(msg);
        throw err;
      } finally {
        setSaving(false);
      }
    },
    [personaId, rules],
  );

  const removeRule = useCallback(
    async (ruleId: string) => {
      if (!personaId) throw new Error("No persona selected");
      const previous = rules;
      setRules((prev) => prev.filter((r) => r.id !== ruleId));
      setSaving(true);
      setError(null);
      try {
        await deletePersonaRule(personaId, ruleId);
      } catch (err) {
        setRules(previous);
        const msg = err instanceof Error ? err.message : "Failed to delete rule";
        setError(msg);
        throw err;
      } finally {
        setSaving(false);
      }
    },
    [personaId, rules],
  );

  const reorder = useCallback(
    async (ruleIds: string[]) => {
      if (!personaId) throw new Error("No persona selected");
      const previous = rules;
      const byId = new Map(previous.map((r) => [r.id, r]));
      const optimistic = ruleIds
        .map((id, idx) => {
          const item = byId.get(id);
          return item ? { ...item, position: idx } : null;
        })
        .filter((r): r is PersonaRule => r !== null);
      if (optimistic.length === previous.length) {
        setRules(optimistic);
      }
      setSaving(true);
      setError(null);
      try {
        const updated = await reorderPersonaRules(personaId, ruleIds);
        setRules(updated);
        return updated;
      } catch (err) {
        setRules(previous);
        const msg =
          err instanceof Error ? err.message : "Failed to reorder rules";
        setError(msg);
        throw err;
      } finally {
        setSaving(false);
      }
    },
    [personaId, rules],
  );

  return { rules, loading, saving, error, reload, addRule, editRule, removeRule, reorder };
}
