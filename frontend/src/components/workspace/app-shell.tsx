"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Activity,
  AlertTriangle,
  Bot,
  CreditCard,
  FileArchive,
  FileText,
  KeyRound,
  LayoutDashboard,
  Link2,
  LogOut,
  Menu,
  PauseCircle,
  PlayCircle,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import { KifiLogo } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/providers";
import { USE_MOCKS } from "@/lib/api/client";
import { useWorkspace } from "@/lib/store";
import { cn, formatDzd } from "@/lib/utils";

const NAV_GROUPS = [
  {
    label: "Workspace",
    items: [
      { href: "/dashboard", label: "Overview", icon: LayoutDashboard },
      { href: "/personas", label: "Personas & Style", icon: Sparkles },
      { href: "/ingestion", label: "Chat Ingestion", icon: FileArchive },
      { href: "/playground", label: "Playground", icon: Bot },
    ],
  },
  {
    label: "Live Operations",
    items: [
      { href: "/channels", label: "Channels", icon: Link2 },
      { href: "/controls", label: "Auto-Reply Controls", icon: SlidersHorizontal },
      { href: "/escalations", label: "Escalations", icon: ShieldAlert },
      { href: "/digests", label: "Group Digests", icon: FileText },
    ],
  },
  {
    label: "Platform",
    items: [
      { href: "/api-keys", label: "API Keys", icon: KeyRound },
      { href: "/billing", label: "Billing & Wallet", icon: CreditCard },
    ],
  },
];

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { notify } = useToast();
  const {
    data,
    loading,
    authRequired,
    apiError,
    activePersonaId,
    setActivePersonaId,
    setGlobalPaused,
    logout,
  } = useWorkspace();
  const [mobileOpen, setMobileOpen] = useState(false);

  const currentNavLabel =
    NAV_GROUPS.flatMap((g) => g.items).find(
      (item) => pathname === item.href || pathname.startsWith(`${item.href}/`),
    )?.label ?? "Workspace";

  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const pendingEscalations = data.escalations.filter(
    (e) => e.status !== "resolved",
  ).length;
  const actionChannels = data.channels.filter(
    (c) => c.status === "action_required" || c.status === "window_warning",
  ).length;

  function handleEmergencyToggle() {
    if (!USE_MOCKS) {
      notify({
        title: "Live controls endpoint not connected yet",
        description:
          "Global pause syncs once live channel control routes are enabled on the server.",
        variant: "info",
      });
      return;
    }
    const next = !data.overview.global_paused;
    setGlobalPaused(next);
    notify({
      title: next ? "Emergency Pause enabled" : "Global auto-reply resumed",
      description: next
        ? "All 4 channels paused immediately. Individual contact settings stay intact."
        : "Individually paused platforms and contacts remain paused.",
      variant: next ? "warning" : "success",
    });
  }

  async function handleLogout() {
    await logout();
    notify({ title: "Signed out", variant: "info" });
    router.push("/login");
  }

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between">
      <div className="space-y-5">
        <div className="flex items-center justify-between px-1">
          <Link href="/" className="w-fit" onClick={() => setMobileOpen(false)}>
            <KifiLogo />
          </Link>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-2 lg:hidden"
            aria-label="Close navigation menu"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Persona Switcher */}
        <div className="rounded-xl border border-line bg-surface p-2.5">
          <label
            htmlFor="workspace-persona-switch"
            className="block font-mono text-[10px] uppercase tracking-[0.12em] text-ink-subtle mb-1"
          >
            Active Persona
          </label>
          <select
            id="workspace-persona-switch"
            value={activePersonaId}
            onChange={(e) => setActivePersonaId(e.target.value)}
            disabled={data.personas.length === 0}
            dir="auto"
            className="w-full rounded-lg border border-line bg-paper px-2.5 py-1.5 text-[12.5px] font-medium text-ink focus:border-accent"
          >
            {data.personas.length === 0 ? (
              <option value="">No persona yet</option>
            ) : (
              data.personas.map((persona) => (
                <option key={persona.id} value={persona.id}>
                  {persona.name} ({persona.status})
                </option>
              ))
            )}
          </select>
        </div>

        {/* Navigation links */}
        <nav aria-label="Workspace navigation" className="space-y-5">
          {NAV_GROUPS.map((group) => (
            <div key={group.label}>
              <p className="px-2.5 mb-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-subtle">
                {group.label}
              </p>
              <ul className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  const active =
                    pathname === item.href ||
                    pathname.startsWith(`${item.href}/`);
                  const badgeCount =
                    item.href === "/escalations"
                      ? pendingEscalations
                      : item.href === "/channels"
                        ? actionChannels
                        : 0;

                  return (
                    <li key={item.href}>
                      <Link
                        href={item.href}
                        aria-current={active ? "page" : undefined}
                        onClick={() => setMobileOpen(false)}
                        className={cn(
                          "flex items-center justify-between rounded-xl px-2.5 py-2 text-[13.5px] font-medium transition-colors",
                          active
                            ? "bg-ink text-paper shadow-sm"
                            : "text-ink-muted hover:bg-surface-2 hover:text-ink",
                        )}
                      >
                        <span className="flex items-center gap-2.5 min-w-0">
                          <Icon className="h-4 w-4 shrink-0" />
                          <span className="truncate">{item.label}</span>
                        </span>
                        {badgeCount > 0 && (
                          <span
                            className={cn(
                              "ml-2 inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1.5 text-[11px] font-mono font-semibold",
                              active
                                ? "bg-accent text-surface"
                                : "bg-accent-soft text-accent-hover",
                            )}
                          >
                            {badgeCount}
                          </span>
                        )}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>
      </div>

      {/* Bottom status / user */}
      <div className="space-y-3 pt-4 border-t border-line">
        <div className="rounded-xl border border-line bg-surface p-3 text-[12px]">
          <div className="flex items-center justify-between text-ink-muted">
            <span>Wallet balance</span>
            <span className="font-mono font-semibold text-ink">
              {formatDzd(data.user.g_balance)}
            </span>
          </div>
          <div className="mt-2 flex items-center gap-1.5 text-[11.5px] text-ink-subtle">
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                data.escalation_bot.linked ? "bg-sage" : "bg-brass",
              )}
            />
            <span className="truncate">
              Bot {data.escalation_bot.linked ? "linked" : "not linked"} · @{data.escalation_bot.bot_handle}
            </span>
          </div>
        </div>

        <div className="flex items-center justify-between px-1 text-[12px] text-ink-subtle">
          <div className="min-w-0">
            <p dir="auto" className="truncate font-medium text-ink">
              {data.user.name || "Guest"}
            </p>
            <p dir="auto" className="truncate text-[11px]">
              {data.user.email ?? "Not signed in"}
            </p>
          </div>
          {!USE_MOCKS ? (
            <button
              type="button"
              onClick={() => void handleLogout()}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11.5px] text-ink-muted hover:bg-surface-2 hover:text-ink cursor-pointer"
              aria-label="Sign out"
            >
              <LogOut className="h-3.5 w-3.5" />
              Out
            </button>
          ) : (
            <Link href="/privacy" className="text-[11px] hover:text-ink underline">
              Legal
            </Link>
          )}
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-dvh bg-paper text-ink flex">
      {/* Desktop sidebar */}
      <aside className="hidden lg:block w-[264px] shrink-0 border-r border-line bg-[#f2ede3] px-4 py-5 sticky top-0 h-dvh overflow-y-auto">
        {sidebarContent}
      </aside>

      {/* Mobile slide-out drawer */}
      {mobileOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Workspace navigation"
          className="fixed inset-0 z-50 lg:hidden"
        >
          <div
            className="absolute inset-0 bg-obsidian/45"
            onClick={() => setMobileOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-[280px] max-w-[85vw] border-r border-line-strong bg-[#f2ede3] px-4 py-5 overflow-y-auto shadow-2xl">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-line bg-paper/92 px-4 sm:px-6 lg:px-8 backdrop-blur-sm">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-line bg-surface text-ink lg:hidden"
              aria-label="Open navigation menu"
            >
              <Menu className="h-4 w-4" />
            </button>
            <span className="truncate text-[14px] font-semibold text-ink sm:hidden">
              {currentNavLabel}
            </span>
            <div className="hidden sm:flex items-center gap-2">
              <Badge tone={USE_MOCKS ? "brass" : "sage"} className="font-mono text-[10.5px]">
                <Activity className="h-3 w-3" />
                {USE_MOCKS ? "Demo Mode" : "Live Workspace"}
              </Badge>
              {(USE_MOCKS || data.escalation_bot.linked) && (
                <Badge tone={data.escalation_bot.linked ? "sage" : "neutral"}>
                  {data.escalation_bot.linked
                    ? "Escalation Bot Connected"
                    : "Escalation Bot Pending"}
                </Badge>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <Button
              type="button"
              variant={data.overview.global_paused ? "primary" : "outline"}
              size="sm"
              disabled={!USE_MOCKS}
              title={
                USE_MOCKS
                  ? undefined
                  : "Available once live channel control routes are connected"
              }
              onClick={handleEmergencyToggle}
              className={cn(
                "rounded-full",
                data.overview.global_paused
                  ? "bg-crimson hover:bg-[#842127] text-surface"
                  : "border-[#e7bec2] bg-crimson-soft text-crimson hover:bg-[#f2d2d5]",
              )}
            >
              {data.overview.global_paused ? (
                <>
                  <PlayCircle className="h-3.5 w-3.5" />
                  <span>Resume All</span>
                </>
              ) : (
                <>
                  <PauseCircle className="h-3.5 w-3.5" />
                  <span>Emergency Pause</span>
                </>
              )}
            </Button>
          </div>
        </header>

        <main className="flex-1 px-4 py-6 sm:px-6 lg:px-8 max-w-[1280px] w-full mx-auto">
          {!USE_MOCKS && authRequired && (
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#e7bec2] bg-crimson-soft px-4 py-3 text-[13px] text-ink">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-crimson shrink-0" />
                <span>Sign in to connect this workspace with your live FastAPI backend.</span>
              </div>
              <Link href="/login">
                <Button size="sm">Sign in</Button>
              </Link>
            </div>
          )}

          {!USE_MOCKS && apiError && !authRequired && (
            <div className="mb-5 flex items-center gap-2 rounded-2xl border border-[#e4cfa1] bg-brass-soft px-4 py-3 text-[13px] text-ink">
              <AlertTriangle className="h-4 w-4 text-brass shrink-0" />
              <span>Backend error: {apiError}</span>
            </div>
          )}

          {loading ? (
            <div className="space-y-4 py-4">
              <div className="h-7 w-56 rounded-lg skeleton-line" />
              <div className="h-28 w-full rounded-2xl skeleton-line" />
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <div className="h-24 rounded-2xl skeleton-line" />
                <div className="h-24 rounded-2xl skeleton-line" />
                <div className="h-24 rounded-2xl skeleton-line" />
                <div className="h-24 rounded-2xl skeleton-line" />
              </div>
            </div>
          ) : !USE_MOCKS && authRequired ? (
            <div className="rounded-2xl border border-line bg-surface p-8 text-center space-y-3">
              <p className="font-display text-[20px] font-semibold text-ink">
                Authentication required
              </p>
              <p className="mx-auto max-w-md text-[13.5px] text-ink-muted">
                Please sign in to load your personas, chat ingestion archive, and workspace settings.
              </p>
              <div className="pt-1">
                <Link href="/login">
                  <Button size="sm">Go to sign in</Button>
                </Link>
              </div>
            </div>
          ) : (
            children
          )}
        </main>
      </div>
    </div>
  );
}
