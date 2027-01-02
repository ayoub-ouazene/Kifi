import type {
  PersonaPrivacySettings,
  PersonaPrivacySettingsUpdate,
  PersonaRule,
  PersonaRuleCreate,
  PersonaRuleUpdate,
} from "./types";

const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

const TOKEN_STORAGE_KEY = "kifi_access_token";

export class PersonaPrivacyApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "PersonaPrivacyApiError";
    this.status = status;
  }
}

function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const token = getStoredToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: "include",
    headers,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const payload = (await res.json()) as { detail?: unknown };
      if (typeof payload.detail === "string" && payload.detail) {
        detail = payload.detail;
      }
    } catch {
      // Non-JSON error body; keep status fallback.
    }
    throw new PersonaPrivacyApiError(detail, res.status);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export function getPersonaPrivacy(
  personaId: string,
): Promise<PersonaPrivacySettings> {
  return requestJson<PersonaPrivacySettings>(
    `/api/v1/personas/${personaId}/privacy`,
  );
}

export function updatePersonaPrivacy(
  personaId: string,
  payload: PersonaPrivacySettingsUpdate,
): Promise<PersonaPrivacySettings> {
  return requestJson<PersonaPrivacySettings>(
    `/api/v1/personas/${personaId}/privacy`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
  );
}

export function listPersonaRules(personaId: string): Promise<PersonaRule[]> {
  return requestJson<PersonaRule[]>(`/api/v1/personas/${personaId}/rules`);
}

export function createPersonaRule(
  personaId: string,
  payload: PersonaRuleCreate,
): Promise<PersonaRule> {
  return requestJson<PersonaRule>(`/api/v1/personas/${personaId}/rules`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePersonaRule(
  personaId: string,
  ruleId: string,
  payload: PersonaRuleUpdate,
): Promise<PersonaRule> {
  return requestJson<PersonaRule>(
    `/api/v1/personas/${personaId}/rules/${ruleId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function deletePersonaRule(
  personaId: string,
  ruleId: string,
): Promise<void> {
  return requestJson<void>(`/api/v1/personas/${personaId}/rules/${ruleId}`, {
    method: "DELETE",
  });
}

export function reorderPersonaRules(
  personaId: string,
  ruleIds: string[],
): Promise<PersonaRule[]> {
  return requestJson<PersonaRule[]>(
    `/api/v1/personas/${personaId}/rules/order`,
    {
      method: "PUT",
      body: JSON.stringify({ rule_ids: ruleIds }),
    },
  );
}
