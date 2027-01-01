import type { Metadata } from "next";
import Link from "next/link";
import { LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = {
  title: "Privacy Policy — Kifi",
  description: "How Kifi collects, encrypts, processes, and deletes messaging and account data.",
};

export default function PrivacyPage() {
  return (
    <LegalShell title="Privacy Policy" updatedAt="December 31, 2026">
      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          1. What Kifi accesses
        </h2>
        <p>
          Kifi processes only the data required to learn your texting style and reply on channels you explicitly connect: <strong className="text-ink">Telegram</strong> (Connected Auto-Reply Bot / Secretary Mode or optional MTProto import), <strong className="text-ink">Instagram</strong> (Business/Creator Login), <strong className="text-ink">Facebook Messenger</strong> (Pages only), and <strong className="text-ink">WhatsApp Business</strong> (Cloud API / Coexistence).
        </p>
        <p>
          We collect your account profile, encrypted platform tokens or Telegram <code className="font-mono text-[13px] text-ink">business_connection_id</code> identifiers, cleaned chat exports you upload into <code className="font-mono text-[13px] text-ink">data_warehouse</code>, selected vector chunks indexed in Qdrant (<code className="font-mono text-[13px] text-ink">kifi_message_chunks</code>), and composite per-contact control states keyed by <code className="font-mono text-[13px] text-ink">(workspace_id, platform, contact_id)</code>.
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          2. WhatsApp BSUID & sensitive data scrubbing
        </h2>
        <p>
          For WhatsApp Business users communicating via usernames without sharing a phone number, Kifi stores the Business-Scoped User ID (<code className="font-mono text-[13px] text-ink">user_id</code>) with a nullable <code className="font-mono text-[13px] text-ink">wa_id</code>. Before indexing uploaded archives, Kifi&apos;s cleaning pipeline drops short threads (&lt;100 messages) and filters configured personal secrets (phone numbers, CCP/RIP numbers, addresses, and passwords).
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          3. Security, human escalation & no model resale
        </h2>
        <p>
          OAuth tokens and optional MTProto <code className="font-mono text-[13px] text-ink">StringSession</code> values are stored encrypted at rest in PostgreSQL. Sensitive, financial, refund, prompt-injection, or low-confidence messages are escalated to your linked Telegram Escalation Bot instead of answered automatically. Kifi never sells your private chats or tokens to third parties.
        </p>
      </section>

      <section className="space-y-2.5">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          4. Your rights & deletion
        </h2>
        <p>
          You may pause replies globally at any time, disconnect any platform from its native app settings, or request full deletion of your database rows and Qdrant vector chunks following our{" "}
          <Link href="/data-deletion" className="text-accent underline">
            Data Deletion Instructions
          </Link>
          .
        </p>
      </section>
    </LegalShell>
  );
}
