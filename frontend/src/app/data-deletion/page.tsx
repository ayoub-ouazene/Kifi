import type { Metadata } from "next";
import { LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = {
  title: "Data Deletion Instructions — Kifi",
  description: "How to remove your Kifi workspace data, connected channels, PostgreSQL rows, and Qdrant vectors.",
};

export default function DataDeletionPage() {
  return (
    <LegalShell title="Data Deletion Instructions" updatedAt="December 31, 2026">
      <p>
        This public page satisfies Meta App Review, Instagram Login, WhatsApp Business, and Telegram privacy requirements for removing user data from Kifi.
      </p>

      <section className="space-y-3">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          Step 1 — Disconnect your channels natively
        </h2>
        <ul className="list-disc pl-5 space-y-1.5">
          <li><strong className="text-ink">Telegram (Auto-Reply Bot):</strong> Open <em>Telegram → Settings → Your Account → Chat Automation</em> and remove Kifi&apos;s bot.</li>
          <li><strong className="text-ink">Facebook / Messenger:</strong> Visit <em>Facebook Settings → Business Integrations</em> and remove Kifi.</li>
          <li><strong className="text-ink">Instagram:</strong> In the Instagram app go to <em>Settings → Messages and story replies → Message controls → Connected tools</em> and turn off message access, then revoke Kifi in Apps &amp; Websites.</li>
          <li><strong className="text-ink">WhatsApp Business:</strong> Remove Kifi&apos;s access inside <em>Meta Business Settings → WhatsApp Accounts</em>.</li>
        </ul>
      </section>

      <section className="space-y-3">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          Step 2 — Request workspace deletion
        </h2>
        <p>
          Send a deletion request from the email tied to your Kifi workspace to <code className="font-mono text-[13px] text-ink">privacy@kifi.dz</code> (placeholder address pending launch) with subject <strong className="text-ink">&quot;Delete My Kifi Data&quot;</strong>, or use the in-app deletion action once live backend routes are enabled.
        </p>
        <p>Upon confirmation, Kifi permanently purges:</p>
        <ul className="list-disc pl-5 space-y-1.5">
          <li>Connected channel mappings and encrypted OAuth / MTProto tokens (<code className="font-mono text-[13px] text-ink">social_accounts</code>, <code className="font-mono text-[13px] text-ink">platform_connections</code>, <code className="font-mono text-[13px] text-ink">business_connections</code>).</li>
          <li>Cleaned chat exports stored in PostgreSQL (<code className="font-mono text-[13px] text-ink">data_warehouse</code>).</li>
          <li>Personas, behavioral rules, escalation records, and per-contact auto-reply control rows.</li>
          <li>All tenant-scoped vector embeddings matching your <code className="font-mono text-[13px] text-ink">user_id</code> in Qdrant (<code className="font-mono text-[13px] text-ink">kifi_message_chunks</code>).</li>
        </ul>
      </section>

      <section className="space-y-3">
        <h2 className="font-display text-[21px] font-semibold text-ink">
          Meta Data Deletion Request Callback format
        </h2>
        <p>
          When Meta invokes Kifi&apos;s signed callback endpoint (<code className="font-mono text-[13px] text-ink">POST /webhooks/meta/data-deletion</code> — to be wired before public launch), the response returns a unique status URL and confirmation code matching Meta&apos;s exact JSON specification:
        </p>
        <pre className="overflow-x-auto rounded-2xl border border-obsidian-line bg-obsidian p-4 font-mono text-[12.5px] leading-relaxed text-[#dbe3de]">
{`{
  "url": "https://kifi.dz/data-deletion?code=kifi_del_8a91c4e2",
  "confirmation_code": "kifi_del_8a91c4e2"
}`}
        </pre>
      </section>
    </LegalShell>
  );
}
