"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Lock, Mail, ShieldCheck } from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useToast } from "@/components/providers";
import { API_BASE_URL, USE_MOCKS, clearAccessToken, loginApi } from "@/lib/api/client";

export default function LoginPage() {
  const router = useRouter();
  const { notify } = useToast();
  const [email, setEmail] = useState(USE_MOCKS ? "ayoub@kifi.dz" : "");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!email.trim() || !email.includes("@")) {
      setError("Enter a valid email address.");
      return;
    }
    if (password.length < 1) {
      setError("Enter your password.");
      return;
    }

    setSubmitting(true);
    if (USE_MOCKS) {
      if (password.length < 6) {
        setError("Password must be at least 6 characters.");
        setSubmitting(false);
        return;
      }
      window.setTimeout(() => {
        notify({
          title: "Signed in to Kifi",
          description: "Mock workspace loaded (NEXT_PUBLIC_USE_MOCKS=true).",
          variant: "success",
        });
        router.push("/dashboard");
      }, 280);
      return;
    }

    try {
      await loginApi(email.trim(), password);
      notify({
        title: "Signed in to Kifi",
        description: "Authenticated against FastAPI backend.",
        variant: "success",
      });
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
      setSubmitting(false);
    }
  }

  function handleOAuth(provider: "Google" | "Meta") {
    if (!USE_MOCKS) {
      clearAccessToken();
      const path = provider === "Google" ? "/auth/google/login" : "/auth/meta/login";
      window.location.href = `${API_BASE_URL}${path}`;
      return;
    }
    notify({
      title: `${provider} OAuth simulated`,
      description:
        provider === "Google"
          ? "Redirecting via GET /auth/google/login (mock mode)."
          : "Redirecting via GET /auth/meta/login (mock mode).",
      variant: "info",
    });
    window.setTimeout(() => router.push("/dashboard"), 320);
  }

  return (
    <div className="min-h-dvh bg-paper text-ink grid lg:grid-cols-[1.05fr_0.95fr]">
      <aside className="hidden lg:flex flex-col justify-between border-r border-line bg-obsidian text-obsidian-ink p-12 relative overflow-hidden">
        <div className="obsidian-grid-bg pointer-events-none absolute inset-0 opacity-50" aria-hidden="true" />
        <div className="relative z-10 flex items-center justify-between">
          <Link href="/" className="inline-flex">
            <KifiLogo variant="dark" />
          </Link>
          <Badge tone="obsidian" className="text-[11px] font-mono">
            ALGIERS · UTC+1
          </Badge>
        </div>

        <div className="relative z-10 max-w-lg space-y-8">
          <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-[#b4c0b8]">
            Your voice, on guardrails
          </p>
          <h1 className="font-editorial text-[52px] leading-[1.04] tracking-[-0.02em] text-obsidian-ink">
            Reply like yourself in <em className="text-[#e88b69]">Darija</em>, without living in your inbox.
          </h1>
          <div className="space-y-3 rounded-2xl border border-obsidian-line bg-[#181d1a] p-5">
            <div className="flex items-center justify-between text-[11.5px] font-mono text-[#9ba8a0]">
              <span>PREVIEW · WHATSAPP BUSINESS</span>
              <span className="text-[#69c29f]">CONF 0.92</span>
            </div>
            <p
              dir="auto"
              className="w-fit max-w-[85%] rounded-2xl rounded-bl-sm bg-[#242c28] px-3.5 py-2.5 text-[13.5px] text-obsidian-ink"
            >
              Salam khoya, kayen livraison l&apos;Oran?
            </p>
            <p
              dir="auto"
              className="ml-auto w-fit max-w-[88%] rounded-2xl rounded-br-sm bg-accent px-3.5 py-2.5 text-[13.5px] text-surface"
            >
              Wa3likoum salam! Oui kayen l&apos;58 wilayas, dok nb3atlek les tarifs.
            </p>
            <p
              dir="auto"
              className="w-fit max-w-[85%] rounded-2xl rounded-bl-sm bg-[#242c28] px-3.5 py-2.5 text-[13.5px] font-arabic text-obsidian-ink"
            >
              يعطيك الصحة خويا 🙏
            </p>
          </div>
        </div>

        <div className="relative z-10 flex items-center gap-2 text-[12.5px] text-[#9ba8a0]">
          <ShieldCheck className="h-4 w-4 text-[#69c29f]" />
          <span>Emergency Pause, privacy guardrails, and human escalation on every reply.</span>
        </div>
      </aside>

      <main className="flex flex-col justify-between p-6 sm:p-10 lg:p-14">
        <div className="flex items-center justify-between">
          <Link href="/" className="lg:hidden">
            <KifiLogo />
          </Link>
          <span className="hidden lg:inline text-[12.5px] text-ink-muted">
            Kifi workspace sign-in
          </span>
          <Link
            href="/signup"
            className="text-[13px] font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-accent"
          >
            Create account
          </Link>
        </div>

        <div className="mx-auto w-full max-w-md py-10">
          <div className="mb-7 space-y-2">
            <h2 className="font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
              Welcome back
            </h2>
            <p className="text-[14.5px] text-ink-muted">
              Sign in to manage personas, connected channels, and escalation alerts.
            </p>
          </div>

          {USE_MOCKS ? (
            <div className="mb-5 rounded-xl border border-dashed border-line-strong bg-surface-2/70 px-3.5 py-2.5 text-[12px] text-ink-muted">
              Demo mode is enabled (<code className="font-mono text-ink">NEXT_PUBLIC_USE_MOCKS=true</code>). Enter any 6+ character password to explore the full workspace.
            </div>
          ) : (
            <div className="mb-5 rounded-xl border border-[#bddacd] bg-sage-soft/65 px-3.5 py-2.5 text-[12px] text-ink-muted">
              Connected to live FastAPI backend (<code className="font-mono text-ink">{API_BASE_URL}</code>).
            </div>
          )}

          <div className="grid grid-cols-2 gap-3 mb-5">
            <Button
              type="button"
              variant="secondary"
              onClick={() => handleOAuth("Google")}
              className="w-full"
            >
              Google
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => handleOAuth("Meta")}
              className="w-full"
            >
              Meta
            </Button>
          </div>

          <div className="relative my-5 flex items-center gap-3 text-[11.5px] uppercase tracking-[0.1em] text-ink-subtle">
            <span className="h-px flex-1 bg-line" />
            <span>or email</span>
            <span className="h-px flex-1 bg-line" />
          </div>

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <div className="space-y-1.5">
              <label htmlFor="login-email" className="block text-[13px] font-medium text-ink">
                Email address
              </label>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-subtle" />
                <input
                  id="login-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  autoComplete="email"
                  placeholder="you@domain.dz"
                  className="h-10 w-full rounded-xl border border-line-strong bg-surface pl-9 pr-3 text-[14px] text-ink placeholder:text-ink-subtle focus:border-accent"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="login-password" className="block text-[13px] font-medium text-ink">
                Password
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-subtle" />
                <input
                  id="login-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  placeholder="••••••••"
                  className="h-10 w-full rounded-xl border border-line-strong bg-surface pl-9 pr-3 text-[14px] text-ink placeholder:text-ink-subtle focus:border-accent"
                />
              </div>
            </div>

            {error && (
              <p role="alert" className="rounded-lg border border-[#e7bec2] bg-crimson-soft px-3 py-2 text-[12.5px] text-crimson">
                {error}
              </p>
            )}

            <Button type="submit" size="lg" className="w-full" disabled={submitting}>
              {submitting ? "Signing in..." : "Enter workspace"}
              <ArrowRight className="h-4 w-4" />
            </Button>
          </form>
        </div>

        <footer className="flex flex-wrap items-center justify-between gap-3 text-[12px] text-ink-subtle border-t border-line pt-4">
          <span>Active channels: Telegram · Instagram · Messenger · WhatsApp</span>
          <div className="flex items-center gap-4">
            <Link href="/privacy" className="hover:text-ink">Privacy</Link>
            <Link href="/terms" className="hover:text-ink">Terms</Link>
            <Link href="/data-deletion" className="hover:text-ink">Data Deletion</Link>
          </div>
        </footer>
      </main>
    </div>
  );
}
