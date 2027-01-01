import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowLeft } from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";

export function LegalShell({
  title,
  updatedAt,
  children,
}: {
  title: string;
  updatedAt: string;
  children: ReactNode;
}) {
  return (
    <div className="min-h-dvh bg-paper text-ink flex flex-col">
      <header className="border-b border-line bg-paper/95 backdrop-blur-sm sticky top-0 z-20">
        <div className="mx-auto flex h-16 max-w-4xl items-center justify-between px-6">
          <Link href="/" className="inline-flex">
            <KifiLogo />
          </Link>
          <div className="flex items-center gap-4 text-[13px] text-ink-muted">
            <Link href="/privacy" className="hover:text-ink">Privacy</Link>
            <Link href="/terms" className="hover:text-ink">Terms</Link>
            <Link href="/data-deletion" className="hover:text-ink">Data Deletion</Link>
          </div>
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
            <Badge tone="brass">Pending legal review before public launch</Badge>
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
          <span>Questions: privacy@kifi.dz (placeholder before launch)</span>
        </div>
      </footer>
    </div>
  );
}
