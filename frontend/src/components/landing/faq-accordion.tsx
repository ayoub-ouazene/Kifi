"use client";

import * as Accordion from "@radix-ui/react-accordion";
import { Plus } from "lucide-react";

const FAQS = [
  {
    q: "Which messaging channels are live right now?",
    a: "Telegram is live end-to-end via Kifi's Connected Auto-Reply Bot (Secretary Mode) and Escalation Bot. Facebook Messenger, Instagram, and WhatsApp Business adapters and webhooks are implemented in the backend, while public production auto-replies on Meta channels are currently unavailable/deferred pending Meta Business Verification, App Review, and publication.",
  },
  {
    q: "Does Kifi really handle Algerian Darija, Arabizi, and French mixing?",
    a: "Yes. Kifi embeds your own cleaned chat history with algerianDeBERTa inside an isolated Qdrant tenant scope, detects whether you write in Arabizi (3, 7, 9, 5, 8, 2) or Arabic script, and explicitly blocks formal Modern Standard Arabic words like 'ماذا' or 'سوف' before replying.",
  },
  {
    q: "Do I need Telegram Premium to connect my personal Telegram account?",
    a: "No. Kifi's recommended Secretary Mode uses a single central Telegram Auto-Reply Bot connected via Settings → Chat Automation with only 'Reply to Messages' enabled. It works on free personal accounts with zero login code or 2FA sharing.",
  },
  {
    q: "What happens if someone asks for my CCP, RIP, or a refund?",
    a: "Kifi never guesses on sensitive messages. Negative constraints, low-confidence scores, and prompt-injection checks hold the draft and send an interactive card straight to your separate Kifi Escalation Bot on Telegram—with Approve, Edit Reply, and Take Over buttons.",
  },
  {
    q: "If I pause Ahmed on Instagram, does it pause Ahmed on Telegram?",
    a: "Never. Every contact is strictly isolated by (workspace, platform, contact_id), and our 3-level control plane (Global → Platform → Contact) never overwrites your saved per-contact settings underneath.",
  },
  {
    q: "How does WhatsApp billing work since October 2026?",
    a: "Meta gives each WhatsApp Business phone number 1,000 free service messages per month. Beyond 1,000, Meta bills per message and pauses delivery unless a payment method is on file in Meta Billing Hub. Kifi surfaces your monthly usage warning before you hit the cap.",
  },
  {
    q: "Can I pay in Algerian Dinars (DZD)?",
    a: "Yes. Plans and prepaid wallet top-ups are designed around DZD pricing with Chargily Pay V2 (EDAHABIA & CIB).",
  },
];

export function FaqAccordion() {
  return (
    <Accordion.Root type="single" collapsible className="divide-y divide-line border-y border-line">
      {FAQS.map((item, idx) => (
        <Accordion.Item key={item.q} value={`faq-${idx}`} className="py-1">
          <Accordion.Header>
            <Accordion.Trigger className="group flex w-full items-center justify-between gap-4 py-4 text-left text-[15.5px] font-medium text-ink transition-colors hover:text-accent cursor-pointer">
              <span>{item.q}</span>
              <Plus className="h-4 w-4 shrink-0 text-ink-muted transition-transform duration-200 group-data-[state=open]:rotate-45 group-data-[state=open]:text-accent" />
            </Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content className="overflow-hidden pb-4 text-[14.5px] leading-relaxed text-ink-muted">
            {item.a}
          </Accordion.Content>
        </Accordion.Item>
      ))}
    </Accordion.Root>
  );
}
