import type { PlatformOnboardingSpec } from "./types";

/**
 * Mirrors backend/live_adapters/onboarding.py verbatim so the UI renders
 * exact prerequisites, setup steps, and limitations before connecting.
 */
export const ONBOARDING_SPECS: PlatformOnboardingSpec[] = [
  {
    platform: "telegram",
    mode: "business_bot",
    display_name: "Telegram — Connected Auto-Reply Bot",
    recommended: true,
    availability: "active",
    account_requirement:
      "Any personal Telegram account (free — no Telegram Premium required). No bot creation needed; connect Kifi's central Kifi Auto-Reply bot.",
    setup_steps: [
      "Open Telegram → Settings → Your Account / Profile → Chat Automation.",
      "Paste or select Kifi's central Kifi Auto-Reply bot username (@kifi_reply_bot).",
      "Choose which private chats Kifi handles ('Only selected chats' or 'All private chats except...' such as new chats / non-contacts).",
      "Grant 'Reply to Messages' only (leave profile, Stars/gifts, stories, and delete-all permissions OFF).",
      "Return to Kifi (or run /status in the bot) to confirm the status switches to Connected.",
    ],
    known_limits: [
      "Private 1:1 chats only (groups and channels are not supported).",
      "Only 1 connected bot is allowed per Telegram account.",
      "24-hour reply window from the contact's last message.",
      "Telegram does not provide retroactive chat history via Connected Bot.",
    ],
    note_for_launch:
      "Secretary Mode (formerly Business Mode) enabled once in @BotFather for Kifi Auto-Reply. Privacy Policy URL required in @BotFather before public launch.",
  },
  {
    platform: "telegram",
    mode: "mtproto",
    display_name: "Telegram — Personal Account via MTProto (Optional)",
    recommended: false,
    availability: "active",
    account_requirement:
      "Personal Telegram account with phone number access (and 2FA cloud password if enabled).",
    setup_steps: [
      "Enter your Telegram phone number in Kifi.",
      "Enter the login code sent inside your Telegram app (plus 2FA password if enabled). Telegram's official 777000 security alert is expected during linking.",
    ],
    known_limits: [
      "Grants full account session access (stored encrypted in PostgreSQL).",
      "Higher rate-limit and ban risk compared to Connected Bot mode.",
      "Kept optional mainly for historical chat import or advanced users.",
    ],
    note_for_launch:
      "Keep Connected Bot (business_bot) highlighted as the default option to protect user accounts.",
  },
  {
    platform: "messenger",
    mode: "facebook_page",
    display_name: "Facebook Page (Messenger)",
    recommended: true,
    availability: "deferred_preview",
    account_requirement:
      "A Facebook Page (public/accessible) where you hold Admin or messaging task access. Personal Facebook profiles, Professional Mode profiles, and Groups are NOT supported.",
    setup_steps: [
      "Create or select a Facebook Page where you hold Admin / messaging task access.",
      "In Kifi, click Connect Facebook, complete Facebook Login, select the Page(s), and approve pages_messaging, pages_show_list, and pages_manage_metadata.",
      "Confirm the Page shows as Connected in Kifi.",
    ],
    known_limits: [
      "Reply-only (the contact must message the Page first).",
      "24-hour standard reply window from the contact's last message.",
      "1 private reply per post comment within 7 days.",
    ],
    note_for_launch:
      "Meta auto-reply on Messenger is currently deferred/unavailable for public users pending Meta Business Verification, App Review, and publication (development preview only; students are not claimed categorically ineligible). Telegram Connected Auto-Reply Bot is the active automated channel.",
  },
  {
    platform: "instagram",
    mode: "instagram_login",
    display_name: "Instagram",
    recommended: true,
    availability: "deferred_preview",
    account_requirement:
      "Instagram Professional account (Business or Creator). Personal accounts cannot connect; switching inside Instagram is free.",
    setup_steps: [
      "Switch your Instagram account to Business or Creator if it is currently Personal.",
      "In Kifi, click Connect Instagram and grant instagram_business_basic and instagram_business_manage_messages.",
      "Mandatory mobile toggle: Instagram App → Profile → ☰ → Settings → Messages and story replies → Message controls → Connected tools → toggle 'Allow access to messages' ON.",
      "If using a Creator account, note the initial sync activates webhook delivery.",
    ],
    known_limits: [
      "Reply-only (no cold DMs; the contact must message you first).",
      "24-hour standard reply window from the contact's last message.",
      "No group DMs.",
      "1,000-byte UTF-8 text limit per outbound message (long messages are auto-split).",
      "Human escalation required by Meta (covered by Kifi Escalation Bot).",
    ],
    note_for_launch:
      "Meta auto-reply on Instagram is currently deferred/unavailable for public users pending Meta Business Verification, App Review, and publication (development preview only; students are not claimed categorically ineligible). Telegram Connected Auto-Reply Bot is the active automated channel.",
  },
  {
    platform: "whatsapp",
    mode: "cloud_api",
    display_name: "WhatsApp Business",
    recommended: true,
    availability: "deferred_preview",
    account_requirement:
      "WhatsApp Business number linked to a Meta Business Portfolio with Admin access. Personal WhatsApp accounts are NOT supported.",
    setup_steps: [
      "Dedicated Cloud API number: choose a number able to receive SMS/voice OTP (export/delete existing app chat history on that number first), complete Meta Embedded Signup, and link it to your Meta Business Portfolio.",
      "Coexistence mode (optional): keep the WhatsApp Business app (v2.24.17+) active alongside Cloud API via Embedded Signup v4/v5. Meta decides eligibility at connection time.",
      "Confirm the phone number shows as Connected (phone_number_id mapped) in Kifi.",
      "Ensure a valid payment method is attached in Meta Billing Hub before exceeding 1,000 free service messages/month per phone number.",
    ],
    known_limits: [
      "24-hour customer service window (approved message templates required outside 24 hours).",
      "Coexistence mode: 20 msg/s throughput cap; replies sent directly from the WhatsApp Business phone app remain free (echoes are ignored by Kifi to avoid loops).",
      "Pricing (since Oct 1, 2026): 1,000 free service messages/month per phone number; Meta charges past 1,000 and stops delivery if no payment method is on file in Billing Hub.",
      "Supports Business-Scoped User IDs (BSUID) when a sender's phone number is omitted.",
      "4,096-character limit per outbound text message.",
    ],
    note_for_launch:
      "Meta auto-reply on WhatsApp Business is currently deferred/unavailable for public users pending Meta Business Verification, App Review, and publication (development preview only; students are not claimed categorically ineligible). Telegram Connected Auto-Reply Bot is the active automated channel.",
  },
];

export function getOnboardingSpec(platform: string, mode?: string) {
  return ONBOARDING_SPECS.find(
    (s) => s.platform === platform && (mode === undefined || s.mode === mode),
  );
}
