"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  Lock,
  MessageSquareQuote,
  ShieldAlert,
  SlidersHorizontal,
} from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { BurstSimulator } from "@/components/landing/burst-simulator";
import { ChannelShowcase } from "@/components/landing/channel-showcase";
import { FaqAccordion } from "@/components/landing/faq-accordion";
import { MagneticButton } from "@/components/landing/magnetic-button";
import { SiteNav } from "@/components/landing/site-nav";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { BILLING_PLANS } from "@/lib/api/mock-data";
import { cn, formatDzd } from "@/lib/utils";

const HERO_WORDS = ["Your", "real", "voice,"];

const STEPS = [
  {
    num: "01",
    icon: MessageSquareQuote,
    title: "Import how you actually text",
    body: "Drop ZIP chat exports from Telegram, WhatsApp, Instagram, or Messenger. Kifi scrubs phone numbers and CCP/RIP details, lets you pick which conversations count, and indexes your anchor/reply style inside an isolated Qdrant tenant.",
  },
  {
    num: "02",
    icon: SlidersHorizontal,
    title: "Connect channels with clear guardrails",
    body: "Attach Telegram Secretary Mode (free, no Premium), Instagram Professional, Facebook Pages, or WhatsApp Business. Set Arabizi vs. Arabic script, banned phrases, and negative constraints before a single live DM goes out.",
  },
  {
    num: "03",
    icon: ShieldAlert,
    title: "Pause anything or take over in one tap",
    body: "Three non-destructive levels—Global, Platform, Contact—keep every conversation under your thumb. When confidence drops or someone pushes for private details, Kifi holds the draft and pings your separate Telegram Escalation Bot.",
  },
];

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-paper text-ink">
      <SiteNav />

      {/* HERO */}
      <section className="relative overflow-hidden pt-28 pb-20 sm:pt-36 sm:pb-24 lg:pt-40 lg:pb-28">
        <div className="tile-grid-bg pointer-events-none absolute inset-0 [mask-image:radial-gradient(ellipse_at_top,black_30%,transparent_76%)]" />
        <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-5 md:px-8 lg:grid-cols-[1.08fr_0.92fr] lg:gap-10">
          <div>
            <motion.div
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
              className="mb-6 flex flex-wrap items-center gap-2"
            >
              <Badge tone="accent">Built for Algerian Darija, Arabizi &amp; Arabic</Badge>
              <span className="font-mono text-[11.5px] text-ink-subtle">
                v0.7 · 4 live channels
              </span>
            </motion.div>

            <h1 className="font-display text-[clamp(2.85rem,6.3vw,5.15rem)] font-semibold leading-[0.98] tracking-[-0.04em] text-ink">
              <span className="block">
                {HERO_WORDS.map((word, idx) => (
                  <motion.span
                    key={word}
                    initial={{ opacity: 0, y: 24 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{
                      duration: 0.52,
                      delay: 0.08 + idx * 0.08,
                      ease: [0.22, 1, 0.36, 1],
                    }}
                    className="mr-[0.22em] inline-block"
                  >
                    {word}
                  </motion.span>
                ))}
              </span>
              <motion.span
                initial={{ opacity: 0, y: 26 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{
                  duration: 0.58,
                  delay: 0.34,
                  ease: [0.22, 1, 0.36, 1],
                }}
                className="font-serif block font-normal italic tracking-[-0.015em] text-accent"
              >
                never formal MSA.
              </motion.span>
            </h1>

            <motion.p
              initial={{ opacity: 0, y: 16 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.5, delay: 0.48, ease: [0.22, 1, 0.36, 1] }}
              className="mt-6 max-w-xl text-[17px] leading-[1.6] text-ink-muted"
            >
              Kifi studies how you reply in Arabizi (
              <span className="font-mono text-[14.5px] text-ink">
                &ldquo;wach rak 3andek wa9t?&rdquo;
              </span>
              ), Arabic Darija (
              <span dir="auto" className="font-arabic-mix text-[16px] text-ink">
                &ldquo;واش راك خويا؟&rdquo;
              </span>
              ), and French—then handles bursts across Telegram, Instagram,
              Messenger, and WhatsApp while escalating sensitive chats back to
              you.
            </motion.p>

            <motion.div
              initial={{ opacity: 0, y: 16 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.5, delay: 0.58, ease: [0.22, 1, 0.36, 1] }}
              className="mt-8 flex flex-wrap items-center gap-3.5"
            >
              <MagneticButton>
                <Link href="/signup">
                  <Button variant="primary" size="lg">
                    Start your workspace
                    <ArrowRight className="h-4 w-4" />
                  </Button>
                </Link>
              </MagneticButton>
              <Link href="/dashboard">
                <Button variant="outline" size="lg">
                  Explore live demo
                  <ArrowUpRight className="h-4 w-4" />
                </Button>
              </Link>
            </motion.div>

            <motion.dl
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ duration: 0.5, delay: 0.72 }}
              className="mt-10 grid max-w-lg grid-cols-3 gap-5 border-t border-line pt-6"
            >
              <div>
                <dt className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-subtle">
                  Dialect model
                </dt>
                <dd className="mt-1 text-[13.5px] font-semibold text-ink">
                  algerianDeBERTa
                </dd>
              </div>
              <div>
                <dt className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-subtle">
                  Burst window
                </dt>
                <dd className="mt-1 text-[13.5px] font-semibold text-ink">
                  3.0s debounce
                </dd>
              </div>
              <div>
                <dt className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-subtle">
                  Safety layer
                </dt>
                <dd className="mt-1 text-[13.5px] font-semibold text-ink">
                  3-level kill switch
                </dd>
              </div>
            </motion.dl>
          </div>

          <motion.div
            initial={{ opacity: 0, y: 24, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ duration: 0.65, delay: 0.25, ease: [0.22, 1, 0.36, 1] }}
          >
            <BurstSimulator />
          </motion.div>
        </div>
      </section>

      {/* EDITORIAL CALLOUT STRIP */}
      <section className="border-y border-line bg-surface-2/70">
        <div className="mx-auto grid max-w-6xl gap-6 px-5 py-8 sm:grid-cols-3 md:px-8">
          <div className="flex items-start gap-3">
            <Lock className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
            <p className="text-[13.5px] leading-relaxed text-ink-muted">
              <strong className="font-semibold text-ink">Tenant-isolated Qdrant.</strong>{" "}
              Every user and persona is filtered separately—no cross-chat leaks.
            </p>
          </div>
          <div className="flex items-start gap-3">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-sage" />
            <p className="text-[13.5px] leading-relaxed text-ink-muted">
              <strong className="font-semibold text-ink">Injection-guarded.</strong>{" "}
              Blocks prompt extraction attempts across Darija, French, and English.
            </p>
          </div>
          <div className="flex items-start gap-3">
            <SlidersHorizontal className="mt-0.5 h-4 w-4 shrink-0 text-ink" />
            <p className="text-[13.5px] leading-relaxed text-ink-muted">
              <strong className="font-semibold text-ink">Fail-closed escalation.</strong>{" "}
              Low confidence holds the message instead of improvising to your client.
            </p>
          </div>
        </div>
      </section>

      {/* HOW IT WORKS */}
      <section id="how" className="mx-auto max-w-6xl px-5 py-20 md:px-8 lg:py-24">
        <div className="max-w-2xl">
          <p className="font-mono text-[11.5px] uppercase tracking-[0.08em] text-accent">
            How it works
          </p>
          <h2 className="mt-2 font-display text-[clamp(2rem,4vw,3.1rem)] font-semibold leading-[1.05] tracking-[-0.03em] text-ink">
            Trained on your chats,{" "}
            <span className="font-serif font-normal italic text-ink-muted">
              never generic templates.
            </span>
          </h2>
        </div>

        <div className="mt-12 grid gap-5 lg:grid-cols-3">
          {STEPS.map((step, i) => {
            const Icon = step.icon;
            return (
              <motion.article
                key={step.num}
                initial={{ opacity: 0, y: 20 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true, amount: 0.25 }}
                transition={{
                  duration: 0.45,
                  delay: i * 0.08,
                  ease: [0.22, 1, 0.36, 1],
                }}
                className="flex flex-col justify-between rounded-3xl border border-line bg-surface p-6"
              >
                <div>
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[12px] font-medium text-ink-subtle">
                      STEP {step.num}
                    </span>
                    <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-surface-2 text-accent">
                      <Icon className="h-4 w-4" />
                    </span>
                  </div>
                  <h3 className="mt-6 font-display text-[21px] font-semibold tracking-[-0.02em] text-ink">
                    {step.title}
                  </h3>
                  <p className="mt-3 text-[14.5px] leading-relaxed text-ink-muted">
                    {step.body}
                  </p>
                </div>
              </motion.article>
            );
          })}
        </div>
      </section>

      {/* CHANNELS */}
      <section id="channels" className="border-y border-line bg-surface-2/50 py-20 lg:py-24">
        <div className="mx-auto max-w-6xl px-5 md:px-8">
          <div className="mb-10 flex flex-col justify-between gap-4 md:flex-row md:items-end">
            <div className="max-w-2xl">
              <p className="font-mono text-[11.5px] uppercase tracking-[0.08em] text-accent">
                Supported channels
              </p>
              <h2 className="mt-2 font-display text-[clamp(2rem,4vw,3.1rem)] font-semibold leading-[1.05] tracking-[-0.03em] text-ink">
                Four active platforms.{" "}
                <span className="font-serif font-normal italic text-ink-muted">
                  Zero hidden caveats.
                </span>
              </h2>
            </div>
            <Link
              href="/channels"
              className="inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-accent hover:text-accent-hover"
            >
              Open channel setup center
              <ArrowUpRight className="h-4 w-4" />
            </Link>
          </div>

          <ChannelShowcase />
        </div>
      </section>

      {/* PRICING */}
      <section id="pricing" className="mx-auto max-w-6xl px-5 py-20 md:px-8 lg:py-24">
        <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
          <div className="max-w-2xl">
            <p className="font-mono text-[11.5px] uppercase tracking-[0.08em] text-accent">
              Pricing · Chargily Pay V2
            </p>
            <h2 className="mt-2 font-display text-[clamp(2rem,4vw,3.1rem)] font-semibold leading-[1.05] tracking-[-0.03em] text-ink">
              Priced honestly in{" "}
              <span className="font-serif font-normal italic">Algerian Dinars.</span>
            </h2>
          </div>
          <p className="text-[13.5px] text-ink-muted">
            Prepaid wallet top-ups via EDAHABIA &amp; CIB. Cancel anytime.
          </p>
        </div>

        <div className="mt-10 grid gap-5 lg:grid-cols-3">
          {BILLING_PLANS.map((plan) => (
            <div
              key={plan.id}
              className={cn(
                "flex flex-col justify-between rounded-3xl border p-6",
                plan.recommended
                  ? "border-ink bg-obsidian text-obsidian-ink"
                  : "border-line bg-surface text-ink",
              )}
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <h3 className="font-display text-[22px] font-semibold tracking-[-0.02em]">
                    {plan.name}
                  </h3>
                  {plan.recommended && <Badge tone="accent">Most popular</Badge>}
                </div>
                <p
                  className={cn(
                    "mt-2 text-[13.5px] leading-relaxed",
                    plan.recommended ? "text-obsidian-muted" : "text-ink-muted",
                  )}
                >
                  {plan.tagline}
                </p>
                <div className="mt-6 flex items-baseline gap-1.5 border-b border-current/12 pb-6">
                  <span className="font-display text-[36px] font-semibold tracking-[-0.03em]">
                    {plan.price_dzd === 0 ? "Free" : formatDzd(plan.price_dzd)}
                  </span>
                  {plan.price_dzd > 0 && (
                    <span
                      className={cn(
                        "text-[13px]",
                        plan.recommended ? "text-obsidian-muted" : "text-ink-muted",
                      )}
                    >
                      / month
                    </span>
                  )}
                </div>
                <ul className="mt-6 space-y-2.5">
                  {plan.highlights.map((item) => (
                    <li
                      key={item}
                      className="flex items-start gap-2.5 text-[13.5px] leading-snug"
                    >
                      <Check
                        className={cn(
                          "mt-0.5 h-4 w-4 shrink-0",
                          plan.recommended ? "text-[#7ccfb0]" : "text-sage",
                        )}
                      />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>

              <Link href="/signup" className="mt-8 block">
                <Button
                  variant={plan.recommended ? "primary" : "outline"}
                  className={cn(
                    "w-full",
                    plan.recommended && "hover:bg-[#d15b35]",
                  )}
                >
                  {plan.price_dzd === 0 ? "Start free" : `Choose ${plan.name}`}
                </Button>
              </Link>
            </div>
          ))}
        </div>
      </section>

      {/* FAQ */}
      <section id="faq" className="mx-auto max-w-4xl px-5 pb-20 md:px-8 lg:pb-24">
        <div className="mb-8">
          <p className="font-mono text-[11.5px] uppercase tracking-[0.08em] text-accent">
            FAQ
          </p>
          <h2 className="mt-2 font-display text-[clamp(1.85rem,3.6vw,2.6rem)] font-semibold tracking-[-0.03em] text-ink">
            Questions people ask first
          </h2>
        </div>
        <FaqAccordion />
      </section>

      {/* FOOTER */}
      <footer className="border-t border-line bg-surface">
        <div className="mx-auto flex max-w-6xl flex-col justify-between gap-8 px-5 py-12 md:flex-row md:items-end md:px-8">
          <div>
            <KifiLogo />
            <p className="mt-3 max-w-sm text-[13.5px] leading-relaxed text-ink-muted">
              Personal AI reply assistant built for Algerian Darija, Arabizi,
              Arabic, and French conversations—with human control first.
            </p>
          </div>
          <div className="flex flex-wrap gap-x-6 gap-y-2 text-[13px] font-medium text-ink-muted">
            <Link href="/dashboard" className="hover:text-ink">
              Dashboard
            </Link>
            <Link href="/channels" className="hover:text-ink">
              Channels
            </Link>
            <Link href="/privacy" className="hover:text-ink">
              Privacy Policy
            </Link>
            <Link href="/terms" className="hover:text-ink">
              Terms of Service
            </Link>
            <Link href="/data-deletion" className="hover:text-ink">
              Data Deletion
            </Link>
          </div>
        </div>
        <div className="border-t border-line px-5 py-4 text-center font-mono text-[11px] text-ink-subtle">
          © {new Date().getFullYear()} Kifi · Crafted in Algiers · Legal routes live for Meta &amp; Telegram review
        </div>
      </footer>
    </div>
  );
}
