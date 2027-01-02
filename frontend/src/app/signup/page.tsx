"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, CheckCircle2, Lock, Mail } from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/providers";
import { API_BASE_URL, USE_MOCKS, clearAccessToken, registerApi } from "@/lib/api/client";

const SETUP_STEPS = [
  {
    step: "01",
    title: "Create your account",
    detail: "Email, Google, or Meta Login.",
  },
  {
    step: "02",
    title: "Create a Darija persona",
    detail: "Choose Arabizi or Arabic script + privacy guardrails.",
  },
  {
    step: "03",
    title: "Upload chat ZIP export",
    detail: "Select clean conversations (100+ msgs) to train style.",
  },
  {
    step: "04",
    title: "Test in Playground & connect channels",
    detail: "Link Telegram, Instagram, Messenger, or WhatsApp once verified.",
  },
];

export default function SignupPage() {
  const router = useRouter();
  const { notify } = useToast();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function handleOAuth(provider: "Google" | "Meta") {
    if (!USE_MOCKS) {
      clearAccessToken();
      const path = provider === "Google" ? "/auth/google/login" : "/auth/meta/login";
      window.location.href = `${API_BASE_URL}${path}`;
      return;
    }
    notify({
      title: `${provider} sign-up simulated`,
      description: `Opening ${provider} onboarding preview (demo mode).`,
      variant: "info",
    });
    window.setTimeout(() => router.push("/personas"), 320);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!email.includes("@")) {
      setError("Enter a valid email address.");
      return;
    }
    if (password.length < 8) {
      setError("Use at least 8 characters for your password.");
      return;
    }

    setSubmitting(true);
    if (USE_MOCKS) {
      window.setTimeout(() => {
        notify({
          title: "Account created (mock mode)",
          description: "Next step: configure your first persona and upload a ZIP archive.",
          variant: "success",
        });
        router.push("/personas");
      }, 280);
      return;
    }

    try {
      await registerApi(email.trim(), password);
      notify({
        title: "Account registered",
        description: "Next step: create your first persona and upload a ZIP export.",
        variant: "success",
      });
      router.push("/personas");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed.");
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-dvh bg-paper text-ink grid lg:grid-cols-[0.95fr_1.05fr]">
      <aside className="hidden lg:flex flex-col justify-between border-r border-line bg-surface-2/70 p-12 tile-grid-bg">
        <Link href="/" className="w-fit">
          <KifiLogo />
        </Link>

        <div className="max-w-md space-y-6">
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-accent">
            Guided onboarding
          </p>
          <h1 className="font-display text-[38px] font-semibold leading-[1.08] tracking-[-0.03em] text-ink">
            Four clear steps before your first live reply.
          </h1>
          <ol className="space-y-4 pt-2">
            {SETUP_STEPS.map((item, idx) => (
              <li
                key={item.step}
                className="flex items-start gap-3.5 rounded-xl border border-line bg-surface p-3.5"
              >
                <span
                  className={
                    idx === 0
                      ? "mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent text-[11px] font-mono font-semibold text-surface"
                      : "mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-line-strong bg-surface-2 text-[11px] font-mono text-ink-muted"
                  }
                >
                  {item.step}
                </span>
                <div>
                  <p className="text-[13.5px] font-semibold text-ink">{item.title}</p>
                  <p className="mt-0.5 text-[12.5px] text-ink-muted">{item.detail}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>

        <p className="flex items-center gap-2 text-[12.5px] text-ink-muted">
          <CheckCircle2 className="h-4 w-4 text-sage" />
          No auto-reply goes live until your persona passes verification.
        </p>
      </aside>

      <main className="flex flex-col justify-between p-6 sm:p-10 lg:p-14">
        <div className="flex items-center justify-between">
          <Link href="/" className="lg:hidden">
            <KifiLogo />
          </Link>
          <span className="hidden lg:inline text-[12.5px] text-ink-muted">
            Step 1 of 4 · Create workspace
          </span>
          <Link
            href="/login"
            className="text-[13px] font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-accent"
          >
            Sign in instead
          </Link>
        </div>

        <div className="mx-auto w-full max-w-md py-8">
          <div className="mb-6 space-y-2">
            <h2 className="font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
              Start your Kifi workspace
            </h2>
            <p className="text-[14.5px] text-ink-muted">
              Free Starter plan included. Add DZD credits via Chargily Pay V2 only when you go live.
            </p>
          </div>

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
              <label htmlFor="signup-email" className="block text-[13px] font-medium text-ink">
                Email address
              </label>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-subtle" />
                <input
                  id="signup-email"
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
              <label htmlFor="signup-password" className="block text-[13px] font-medium text-ink">
                Password
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-subtle" />
                <input
                  id="signup-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="new-password"
                  placeholder="Minimum 8 characters"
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
              {submitting ? "Creating workspace..." : "Create workspace"}
              <ArrowRight className="h-4 w-4" />
            </Button>

            <p className="text-[12px] leading-relaxed text-ink-subtle">
              By continuing you agree to our{" "}
              <Link href="/terms" className="underline hover:text-ink">Terms</Link> and{" "}
              <Link href="/privacy" className="underline hover:text-ink">Privacy Policy</Link>.
            </p>
          </form>
        </div>

        <footer className="flex flex-wrap items-center justify-between gap-3 text-[12px] text-ink-subtle border-t border-line pt-4">
          <span>Zero dark patterns · delete your data anytime</span>
          <Link href="/data-deletion" className="hover:text-ink">Data Deletion Instructions</Link>
        </footer>
      </main>
    </div>
  );
}
