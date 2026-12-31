import type { Metadata } from "next";
import Link from "next/link";
import { LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = {
  title: "Terms of Service — Kifi",
  description: "Terms governing use of Kifi's Darija auto-reply and summarization workspace.",
};

export default function TermsPage() {
  return (
    <LegalShell title="Terms of Service" updatedAt="December 31, 2026">
      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          1. Authorized accounts & platform rules
        </h2>
        <p>
          You may only connect social accounts you own or administer (including Facebook Pages where you hold Admin/messaging task rights, Instagram Professional accounts, WhatsApp Business numbers in your Meta Business Portfolio, and your own personal Telegram account). You remain responsible for complying with Meta Platform Terms, WhatsApp Business Messaging Policies, and Telegram&apos;s Bot &amp; Terms of Service.
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          2. 24-hour reply windows & third-party billing
        </h2>
        <p>
          All connected messaging channels enforce platform reply windows (typically 24 hours from the contact&apos;s last incoming message). On WhatsApp Business, Meta grants 1,000 free service messages per phone number per month (since October 1, 2026); messages beyond that quota require a valid payment method directly inside Meta Billing Hub.
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          3. Human-in-the-loop responsibility
        </h2>
        <p>
          Kifi enforces negative constraints, confidence thresholds, and Escalation Bot alerts, including mandatory human handoff flows on Instagram. Because automated language models can occasionally produce imperfect drafts, you should review escalations, configure behavioral rules, and test personas in the Playground before connecting live audiences.
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          4. Optional MTProto disclaimer
        </h2>
        <p>
          Telegram Connected Bot (Secretary Mode) is the recommended default. If you voluntarily enable optional MTProto (Telethon) access for historical import, you acknowledge it grants broader session access and carries higher platform rate-limit or restriction risk.
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          5. DZD wallet & Chargily Pay V2
        </h2>
        <p>
          Prepaid wallet balances (<code className="font-mono text-[13px] text-ink">g_balance</code>) and monthly subscriptions are billed in Algerian Dinars (DZD) via Chargily Pay V2 once live billing launches. Per-persona spend caps (<code className="font-mono text-[13px] text-ink">limit_balance</code>) stop automated usage before exceeding your chosen budget. See also our{" "}
          <Link href="/privacy" className="text-accent underline">
            Privacy Policy
          </Link>
          .
        </p>
      </section>
    </LegalShell>
  );
}
