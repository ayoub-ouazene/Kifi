"""Structured platform onboarding specs and pre-launch compliance checklist."""

from .schemas import ComplianceChecklistItem, Platform, PlatformOnboardingSpec

_LAUNCH_META_NOTE = (
    "Meta production approvals (Business Verification, App Review / Advanced "
    "Access, provider verification where applicable, and Live Mode / Publish) "
    "are not pursued for this student project now; only development/app-role "
    "testing applies until those approvals are completed."
)

ONBOARDING_SPECS: tuple[PlatformOnboardingSpec, ...] = (
    PlatformOnboardingSpec(
        platform="telegram",
        mode="business_bot",
        display_name="Telegram — Connected Auto-Reply Bot (Recommended)",
        recommended=True,
        account_requirement=(
            "Any personal Telegram account (free — no Telegram Premium required). "
            "No bot creation needed; connect Kifi's central Kifi Auto-Reply bot."
        ),
        setup_steps=[
            "Open Telegram → Settings → Your Account / Profile → Chat Automation.",
            "Paste or select Kifi's central Kifi Auto-Reply bot username (TELEGRAM_BUSINESS_BOT_USERNAME).",
            "Choose which private chats Kifi handles ('Only selected chats' or 'All private chats except...' such as new chats / non-contacts).",
            "Grant 'Reply to Messages' only (leave profile, Stars/gifts, stories, and delete-all permissions OFF).",
            "Return to Kifi (or run /status in the bot) to confirm the status switches to Connected.",
        ],
        known_limits=[
            "Private 1:1 chats only (groups and channels are not supported).",
            "Only 1 connected bot is allowed per Telegram account.",
            "24-hour reply window from the contact's last message.",
            "Telegram does not provide retroactive chat history via Connected Bot.",
        ],
        note_for_launch=(
            "Enable Secretary Mode (formerly Business Mode) once in @BotFather for "
            "Kifi Auto-Reply, and add Kifi's public Privacy Policy URL in @BotFather "
            "before public launch."
        ),
    ),
    PlatformOnboardingSpec(
        platform="telegram",
        mode="mtproto",
        display_name="Telegram — Personal Account via MTProto (Optional)",
        recommended=False,
        account_requirement=(
            "Personal Telegram account with phone number access "
            "(and 2FA cloud password if enabled)."
        ),
        setup_steps=[
            "Enter your Telegram phone number in Kifi.",
            "Enter the login code sent inside your Telegram app (plus 2FA password if enabled).",
        ],
        known_limits=[
            "Grants full account session access (stored encrypted in PostgreSQL).",
            "Higher rate-limit and ban risk compared to Connected Bot mode.",
            "Kept optional mainly for historical chat import or advanced users.",
        ],
        note_for_launch=(
            "Keep Connected Bot (business_bot) highlighted as the default option "
            "to protect user accounts."
        ),
    ),
    PlatformOnboardingSpec(
        platform="messenger",
        mode="facebook_page",
        display_name="Facebook Page (Messenger)",
        recommended=True,
        account_requirement=(
            "A Facebook Page (public/accessible) where you hold Admin or messaging "
            "task access. Personal Facebook profiles, Professional Mode profiles, "
            "and Groups are NOT supported."
        ),
        setup_steps=[
            "Create or select a Facebook Page where you hold Admin / messaging task access.",
            "In Kifi, click Connect Facebook, complete Facebook Login, select the Page(s), and approve pages_messaging, pages_show_list, and pages_manage_metadata.",
            "Confirm the Page shows as Connected in Kifi.",
        ],
        known_limits=[
            "Reply-only (the contact must message the Page first).",
            "24-hour standard reply window from the contact's last message.",
            "1 private reply per post comment within 7 days.",
        ],
        note_for_launch=_LAUNCH_META_NOTE,
    ),
    PlatformOnboardingSpec(
        platform="instagram",
        mode="instagram_login",
        display_name="Instagram",
        recommended=True,
        account_requirement=(
            "Instagram Professional account (Business or Creator). Personal accounts "
            "cannot connect; switching inside Instagram is free."
        ),
        setup_steps=[
            "Switch your Instagram account to Business or Creator if it is currently Personal.",
            "In Kifi, click Connect Instagram and complete Unified Login (Facebook Login for Business) or standalone Instagram Login permissions when available.",
            "Mandatory mobile toggle: Instagram App → Profile → ☰ → Settings → Messages and story replies → Message controls → Connected tools → toggle 'Allow access to messages' ON.",
            "If using a Creator account, note the initial sync activates webhook delivery.",
        ],
        known_limits=[
            "Reply-only (no cold DMs; the contact must message you first).",
            "24-hour standard reply window from the contact's last message.",
            "No group DMs.",
            "1,000-byte UTF-8 text limit per outbound message (long messages are auto-split).",
            "Human escalation required by Meta (covered by Kifi Escalation Bot).",
        ],
        note_for_launch=_LAUNCH_META_NOTE,
    ),
    PlatformOnboardingSpec(
        platform="whatsapp",
        mode="cloud_api",
        display_name="WhatsApp Business",
        recommended=True,
        account_requirement=(
            "WhatsApp Business number linked to a Meta Business Portfolio with Admin "
            "access. Personal WhatsApp accounts are NOT supported."
        ),
        setup_steps=[
            "Dedicated Cloud API number: choose a number able to receive SMS/voice OTP (export/delete existing app chat history on that number first), complete Meta Embedded Signup, and link it to your Meta Business Portfolio.",
            "Coexistence mode (optional): keep the WhatsApp Business app (v2.24.17+) active alongside Cloud API via Embedded Signup v4/v5. Meta decides eligibility at connection time.",
            "Confirm the phone number shows as Connected (phone_number_id mapped) in Kifi.",
            "Ensure a valid payment method is attached in Meta Billing Hub before exceeding 1,000 free service messages/month per phone number.",
        ],
        known_limits=[
            "24-hour customer service window (approved message templates required outside 24 hours).",
            "Coexistence mode: 20 msg/s throughput cap; replies sent directly from the WhatsApp Business phone app remain free (echoes are ignored by Kifi to avoid loops).",
            "Pricing (since Oct 1, 2026): 1,000 free service messages/month per phone number; Meta charges past 1,000 and stops delivery if no payment method is on file in Billing Hub.",
            "Supports Business-Scoped User IDs (BSUID) when a sender's phone number is omitted.",
            "4,096-character limit per outbound text message.",
        ],
        note_for_launch=_LAUNCH_META_NOTE,
    ),
)

PRE_LAUNCH_COMPLIANCE_CHECKLIST: tuple[ComplianceChecklistItem, ...] = (
    ComplianceChecklistItem(
        id="meta-privacy-policy",
        area="Meta App Settings → Basic",
        title="Privacy Policy URL",
        details=(
            "Live HTTPS plain HTML page explaining collected data and usage, "
            "with no login wall or cookie blocker."
        ),
        required_for=["messenger", "instagram", "whatsapp"],
    ),
    ComplianceChecklistItem(
        id="meta-terms-of-service",
        area="Meta App Settings → Basic",
        title="Terms of Service URL",
        details="Public HTTPS Terms of Service URL (required before switching to Live Mode).",
        required_for=["messenger", "instagram", "whatsapp"],
    ),
    ComplianceChecklistItem(
        id="meta-user-data-deletion",
        area="Meta App Settings → Basic",
        title="User Data Deletion URL or Callback",
        details=(
            "Provide either a Data Deletion Instructions URL (step-by-step guide) "
            "OR a Data Deletion Request Callback URL returning "
            '{"url": "<status_url>", "confirmation_code": "<code>"}.'
        ),
        required_for=["messenger", "instagram", "whatsapp"],
    ),
    ComplianceChecklistItem(
        id="meta-app-identity",
        area="Meta App Settings → Basic",
        title="App Icon, Category, and App Domains",
        details="Upload a valid App Icon, pick the app Category, and list production App Domains.",
        required_for=["messenger", "instagram", "whatsapp"],
    ),
    ComplianceChecklistItem(
        id="meta-live-mode-webhooks",
        area="Meta App Deployment",
        title="Switch App Mode → Live & Reconfigure 3 Webhook URLs",
        details=(
            "Switch to Live Mode (Business apps use Access Levels instead of a Mode toggle) "
            "and move /webhooks/meta/messenger, /webhooks/meta/instagram, and "
            "/webhooks/meta/whatsapp from ngrok to the production HTTPS domain "
            "(Include Values ON, Graph API v27.0)."
        ),
        required_for=["messenger", "instagram", "whatsapp"],
    ),
    ComplianceChecklistItem(
        id="meta-app-review",
        area="Meta Business Verification & App Review",
        title="Advanced Access Approvals + Screencast Demo",
        details=(
            "Complete Business Verification and App Review for pages_messaging, "
            "instagram_business_manage_messages, and whatsapp_business_messaging "
            "(plus whatsapp_business_management if subscribing to template/account fields) "
            "with a clear screencast demo."
        ),
        required_for=["messenger", "instagram", "whatsapp"],
    ),
    ComplianceChecklistItem(
        id="whatsapp-billing-hub",
        area="Meta Billing Hub",
        title="WhatsApp Payment Method on File",
        details=(
            "Attach a valid payment method before exceeding 1,000 free service "
            "messages/month per phone number (since Oct 1, 2026, Meta stops delivery "
            "past 1,000 if no payment method is attached)."
        ),
        required_for=["whatsapp"],
    ),
    ComplianceChecklistItem(
        id="telegram-privacy-policy",
        area="Telegram @BotFather",
        title="Kifi Auto-Reply Privacy Policy URL & Secretary Mode",
        details=(
            "Ensure Secretary Mode (formerly Business Mode) is enabled once on "
            "Kifi Auto-Reply and set its public Privacy Policy URL inside @BotFather."
        ),
        required_for=["telegram"],
    ),
)


def list_onboarding_specs() -> list[PlatformOnboardingSpec]:
    """Return all active platform onboarding specs in display order."""
    return list(ONBOARDING_SPECS)


def get_onboarding_spec(
    platform: Platform, mode: str | None = None
) -> PlatformOnboardingSpec | None:
    """Look up a specific onboarding spec by *platform* and optional *mode*."""
    for spec in ONBOARDING_SPECS:
        if spec.platform == platform and (mode is None or spec.mode == mode):
            return spec
    return None


def list_pre_launch_checklist() -> list[ComplianceChecklistItem]:
    """Return the pre-launch compliance checklist items in order."""
    return list(PRE_LAUNCH_COMPLIANCE_CHECKLIST)
