"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { ArrowLeft } from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const LEGAL_LINKS = [
  { href: "/privacy", label: "Privacy" },
  { href: "/terms", label: "Terms" },
  { href: "/data-deletion", label: "Data Deletion" },
];

export function LegalShell({
  title,
  updatedAt,
  children,
}: {
  title: string;
  updatedAt: string;
  children: ReactNode;
}) {
  const pathname = usePathname();

  return (
    <div className="min-h-dvh bg-paper text-ink flex flex-col">
      <header className="border-b border-line bg-paper/95 backdrop-blur-sm sticky top-0 z-20">
        <div className="mx-auto flex h-16 max-w-4xl items-center justify-between px-6">
          <Link href="/" className="inline-flex">
            <KifiLogo />
          </Link>
          <nav aria-label="Legal navigation" className="flex items-center gap-4 text-[13px] text-ink-muted">
            {LEGAL_LINKS.map((item) => {
              const active = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "transition-colors hover:text-ink",
                    active && "font-semibold text-ink underline decoration-accent underline-offset-4",
                  )}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto w-full max-w-3xl flex-1 px-6 py-12 space-y-8">
        <div className="space-y-3 border-b border-line pb-6">
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-ink-muted hover:text-ink"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Kifi
          </Link>
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <Badge tone="brass">Draft policy</Badge>
            <span className="font-mono text-[11px] text-ink-subtle">
              Updated {updatedAt}
            </span>
          </div>
          <h1 className="font-display text-[36px] font-semibold tracking-[-0.03em] text-ink">
            {title}
          </h1>
        </div>

        <article className="space-y-6 text-[15px] leading-[1.7] text-ink-muted">
          {children}
        </article>
      </main>

      <footer className="border-t border-line py-8">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3 px-6 text-[12.5px] text-ink-subtle">
          <span>Kifi · Algiers, Algeria</span>
          <span>Contact: privacy@kifi.dz</span>
        </div>
      </footer>
    </div>
  );
}
