/** TypeScript mirrors of backend/app/schemas/persona_privacy.py. */

export type PersonaRuleType = "negative_constraint" | "hardcoded_rule";

export interface PersonaPrivacySettings {
  persona_id: string;
  never_mention_legal_name: boolean;
  never_share_location: boolean;
  never_share_phone_numbers: boolean;
  never_share_links: boolean;
  created_at: string;
  updated_at: string;
}

export interface PersonaPrivacySettingsUpdate {
  never_mention_legal_name: boolean;
  never_share_location: boolean;
  never_share_phone_numbers: boolean;
  never_share_links: boolean;
}

export interface PersonaRule {
  id: string;
  persona_id: string;
  rule_type: PersonaRuleType;
  rule_text: string;
  position: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface PersonaRuleCreate {
  rule_text: string;
  rule_type?: PersonaRuleType;
  position?: number;
  is_active?: boolean;
}

export interface PersonaRuleUpdate {
  rule_text?: string;
  rule_type?: PersonaRuleType;
  position?: number;
  is_active?: boolean;
}
