"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, Loader2 } from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import {
  clearAccessToken,
  exchangeOAuthCodeApi,
  getMeApi,
} from "@/lib/api/client";

export default function OAuthCompletePage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;

    async function completeOAuth() {
      const hash =
        typeof window !== "undefined" ? window.location.hash.slice(1) : "";
      const params = new URLSearchParams(hash);
      const code = params.get("code")?.trim() || null;

      if (code && typeof window !== "undefined") {
        // Strip the short-lived handoff code from the address bar immediately.
        window.history.replaceState(null, "", window.location.pathname);
        await exchangeOAuthCodeApi(code);
        await getMeApi();
        return;
      }

      clearAccessToken();
      await getMeApi();
    }

    completeOAuth()
      .then(() => {
        if (active) router.replace("/dashboard");
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof Error
              ? err.message
              : "Could not verify your OAuth session cookie.",
          );
        }
      });

    return () => {
      active = false;
    };
  }, [router]);

  return (
    <div className="min-h-dvh bg-paper text-ink flex items-center justify-center p-6">
      <div className="w-full max-w-md rounded-2xl border border-line bg-surface p-8 text-center space-y-4">
        <div className="flex justify-center">
          <KifiLogo />
        </div>
        {error ? (
          <>
            <AlertTriangle className="mx-auto h-7 w-7 text-crimson" />
            <h1 className="font-display text-[22px] font-semibold">
              Sign-in incomplete
            </h1>
            <p className="text-[13.5px] text-ink-muted">{error}</p>
            <Link href="/login" className="block pt-2">
              <Button className="w-full">Back to sign in</Button>
            </Link>
          </>
        ) : (
          <>
            <Loader2 className="mx-auto h-6 w-6 animate-spin text-accent" />
            <h1 className="font-display text-[22px] font-semibold">
              Completing sign-in
            </h1>
            <p className="inline-flex items-center justify-center gap-1.5 text-[13px] text-ink-muted">
              <CheckCircle2 className="h-4 w-4 text-sage" />
              Verifying your workspace session...
            </p>
          </>
        )}
      </div>
    </div>
  );
}
