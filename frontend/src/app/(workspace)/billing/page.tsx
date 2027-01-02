"use client";

import { useState } from "react";
import { Check, CreditCard, Download, FileText, Plus, Search, Wallet } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { useToast } from "@/components/providers";
import { USE_MOCKS } from "@/lib/api/client";
import { BILLING_PLANS } from "@/lib/api/mock-data";
import type { LedgerEntry } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, formatDzd, formatRelativeTime } from "@/lib/utils";

const TOPUP_AMOUNTS = [1000, 2500, 5000, 10000];

export default function BillingPage() {
  const { data, topUpWallet } = useWorkspace();
  const { notify } = useToast();
  const [topupOpen, setTopupOpen] = useState(false);
  const [amount, setAmount] = useState(2500);
  const [ledgerKind, setLedgerKind] = useState<"all" | LedgerEntry["kind"]>("all");
  const [ledgerSearch, setLedgerSearch] = useState("");
  const [activeReceipt, setActiveReceipt] = useState<LedgerEntry | null>(null);
  const currentPlanId = data.user.is_premium ? "creator" : "starter";

  const filteredLedger = data.ledger.filter((row) => {
    const matchesKind = ledgerKind === "all" || row.kind === ledgerKind;
    const q = ledgerSearch.trim().toLowerCase();
    const matchesQ =
      !q ||
      row.label.toLowerCase().includes(q) ||
      row.provider.toLowerCase().includes(q) ||
      row.id.toLowerCase().includes(q);
    return matchesKind && matchesQ;
  });

  function buildReceiptText(row: LedgerEntry): string {
    return [
      "KIFI — PREPAID DZD TRANSACTION RECEIPT",
      "======================================",
      `Receipt ID   : ${row.id}`,
      `Date         : ${row.date}`,
      `Account      : ${data.user.name || "Workspace Owner"} (${data.user.email ?? "local"})`,
      `Description  : ${row.label}`,
      `Provider     : ${row.provider}`,
      `Kind         : ${row.kind}`,
      `Status       : ${row.status.toUpperCase()}`,
      `Amount       : ${row.amount_dzd >= 0 ? "+" : ""}${formatDzd(row.amount_dzd)}`,
      "",
      "Generated from Kifi Billing Portal (Chargily Pay V2).",
    ].join("\n");
  }

  function downloadReceipt(row: LedgerEntry) {
    const content = buildReceiptText(row);
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `kifi-receipt-${row.id}.txt`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    notify({
      title: "Receipt downloaded",
      description: `Saved kifi-receipt-${row.id}.txt`,
      variant: "success",
    });
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
            Chargily Pay V2 · Prepaid DZD
          </p>
          <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
            Billing & Wallet
          </h1>
        </div>

        <Dialog open={topupOpen} onOpenChange={setTopupOpen}>
          <DialogTrigger asChild>
            <Button size="sm" disabled={!USE_MOCKS}>
              <Plus className="h-4 w-4" />
              Top up wallet
            </Button>
          </DialogTrigger>
          <DialogContent
            title="Top up DZD wallet"
            description="Simulated Chargily Pay V2 checkout (EDAHABIA / CIB)."
          >
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                {TOPUP_AMOUNTS.map((val) => (
                  <button
                    key={val}
                    type="button"
                    onClick={() => setAmount(val)}
                    className={cn(
                      "rounded-xl border py-3 font-mono text-[13px] font-semibold cursor-pointer",
                      amount === val
                        ? "border-accent bg-accent-soft text-accent-hover"
                        : "border-line-strong bg-paper text-ink hover:bg-surface-2",
                    )}
                  >
                    {formatDzd(val)}
                  </button>
                ))}
              </div>
              <p className="text-[12.5px] text-ink-muted">
                No real charge occurs in demo preview. Confirming appends a sample receipt to the ledger.
              </p>
              <div className="flex justify-end gap-2">
                <Button variant="ghost" onClick={() => setTopupOpen(false)}>
                  Cancel
                </Button>
                <Button
                  onClick={() => {
                    topUpWallet(amount);
                    setTopupOpen(false);
                    notify({
                      title: `${formatDzd(amount)} credited`,
                      description: "Simulated Chargily Pay V2 receipt added to ledger.",
                      variant: "success",
                    });
                  }}
                >
                  <CreditCard className="h-4 w-4" />
                  Confirm {formatDzd(amount)}
                </Button>
              </div>
            </div>
          </DialogContent>
        </Dialog>
      </div>

      {/* Balance + persona caps */}
      <div className="grid gap-5 lg:grid-cols-[0.9fr_1.1fr]">
        <section className="rounded-2xl border border-line bg-obsidian text-obsidian-ink p-6 flex flex-col justify-between gap-6">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.12em] text-[#9ba8a0]">
              <Wallet className="h-4 w-4 text-[#e88b69]" />
              Global wallet balance
            </span>
            <Badge tone="obsidian">{data.user.is_premium ? "Creator Plan" : "Starter Plan"}</Badge>
          </div>
          <div>
            <p className="font-display text-[44px] font-semibold tracking-[-0.04em] leading-none">
              {formatDzd(data.user.g_balance)}
            </p>
            <p className="mt-2 text-[13px] text-[#9ba8a0]">
              Pay-as-you-go inference deductions capped per persona below.
            </p>
          </div>
        </section>

        <section className="rounded-2xl border border-line bg-surface p-5 space-y-4">
          <h2 className="font-display text-[18px] font-semibold text-ink">
            Per-persona spend caps
          </h2>
          {data.personas.length === 0 ? (
            <p className="rounded-xl border border-dashed border-line-strong bg-paper px-4 py-6 text-center text-[13px] text-ink-muted">
              No personas yet — spend caps appear once you create a persona.
            </p>
          ) : (
            <div className="space-y-3.5">
              {data.personas.map((p) => {
                const pct = Math.min(
                  100,
                  Math.round((p.consumption / Math.max(1, p.limit_balance)) * 100),
                );
                return (
                  <div key={p.id} className="space-y-1.5">
                    <div className="flex items-center justify-between text-[13px]">
                      <span dir="auto" className="font-medium text-ink">{p.name}</span>
                      <span className="font-mono text-[12px] text-ink-muted">
                        {formatDzd(p.consumption)} / {formatDzd(p.limit_balance)}
                      </span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-surface-2">
                      <div
                        className={cn(
                          "h-full transition-all",
                          pct >= 80 ? "bg-accent" : "bg-sage",
                        )}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {/* Plans */}
      <section className="grid gap-4 lg:grid-cols-3">
        {BILLING_PLANS.map((plan) => {
          const isCurrent = plan.id === currentPlanId;
          return (
          <div
            key={plan.id}
            className={cn(
              "rounded-2xl border p-5 flex flex-col justify-between gap-5",
              isCurrent
                ? "border-ink bg-surface shadow-[0_10px_34px_rgba(20,24,22,0.08)]"
                : "border-line bg-surface/80",
            )}
          >
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="font-display text-[20px] font-semibold text-ink">
                  {plan.name}
                </h3>
                {isCurrent && <Badge tone="accent">Current plan</Badge>}
              </div>
              <p className="font-display text-[32px] font-semibold tracking-[-0.03em] text-ink leading-none">
                {plan.price_dzd === 0 ? "Free" : formatDzd(plan.price_dzd)}
                {plan.price_dzd > 0 && (
                  <span className="ml-1 font-sans text-[13px] font-normal text-ink-muted">
                    /mo
                  </span>
                )}
              </p>
              <p className="text-[13px] text-ink-muted">{plan.tagline}</p>
              <ul className="space-y-2 pt-2 text-[12.5px] text-ink">
                {plan.highlights.map((item) => (
                  <li key={item} className="flex items-start gap-2">
                    <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-sage" />
                    <span>{item}</span>
                  </li>
                ))}
              </ul>
            </div>
            <Button
              variant={isCurrent ? "secondary" : "outline"}
              size="sm"
              disabled={isCurrent || !USE_MOCKS}
              onClick={() =>
                notify({
                  title: `${plan.name} switch simulated`,
                  description: "Plan checkout preview (demo mode).",
                  variant: "info",
                })
              }
            >
              {isCurrent ? "Active" : `Select ${plan.name}`}
            </Button>
          </div>
          );
        })}
      </section>

      {/* Ledger */}
      <section className="rounded-2xl border border-line bg-surface overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-line px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="font-display text-[18px] font-semibold text-ink">
            Transaction ledger &amp; receipts
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
              <input
                value={ledgerSearch}
                onChange={(e) => setLedgerSearch(e.target.value)}
                dir="auto"
                placeholder="Search receipt or ID..."
                className="h-8 w-44 rounded-lg border border-line-strong bg-paper pl-8 pr-2.5 text-[12px] focus:border-accent"
              />
            </div>
            <select
              value={ledgerKind}
              onChange={(e) => setLedgerKind(e.target.value as "all" | LedgerEntry["kind"])}
              aria-label="Filter transactions by type"
              className="h-8 rounded-lg border border-line-strong bg-paper px-2.5 text-[12px]"
            >
              <option value="all">All entries</option>
              <option value="topup">Top-ups</option>
              <option value="plan">Plan charges</option>
              <option value="usage">Inference usage</option>
            </select>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[680px] text-left text-[13px]">
            <thead className="border-b border-line bg-paper font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
              <tr>
                <th className="px-5 py-3">Description</th>
                <th className="px-4 py-3">Provider</th>
                <th className="px-4 py-3">Date</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-right">Amount</th>
                <th className="px-5 py-3 text-right">Receipt</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {filteredLedger.map((row) => (
                <tr key={row.id}>
                  <td className="px-5 py-3.5 font-medium text-ink">
                    <p>{row.label}</p>
                    <p className="font-mono text-[10.5px] text-ink-subtle">{row.id}</p>
                  </td>
                  <td className="px-4 py-3.5 text-ink-muted">{row.provider}</td>
                  <td className="px-4 py-3.5 font-mono text-[11.5px] text-ink-subtle">
                    {formatRelativeTime(row.date)}
                  </td>
                  <td className="px-4 py-3.5">
                    <Badge tone={row.status === "paid" ? "sage" : "brass"}>
                      {row.status}
                    </Badge>
                  </td>
                  <td
                    className={cn(
                      "px-4 py-3.5 text-right font-mono font-semibold",
                      row.amount_dzd >= 0 ? "text-sage" : "text-ink",
                    )}
                  >
                    {row.amount_dzd >= 0 ? "+" : ""}
                    {formatDzd(row.amount_dzd)}
                  </td>
                  <td className="px-5 py-3.5 text-right">
                    <div className="inline-flex items-center gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setActiveReceipt(row)}
                        aria-label={`Preview receipt ${row.id}`}
                      >
                        <FileText className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => downloadReceipt(row)}
                      >
                        <Download className="h-3.5 w-3.5" />
                        Receipt
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
              {filteredLedger.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-5 py-10 text-center text-ink-muted">
                    No billing transactions match this filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Receipt preview dialog */}
      <Dialog
        open={activeReceipt !== null}
        onOpenChange={(open) => {
          if (!open) setActiveReceipt(null);
        }}
      >
        {activeReceipt && (
          <DialogContent
            title="Transaction Receipt"
            description={`${activeReceipt.provider} · ${activeReceipt.id}`}
          >
            <div className="space-y-4">
              <pre className="overflow-x-auto rounded-xl border border-line bg-paper p-4 font-mono text-[12px] leading-relaxed text-ink">
                {buildReceiptText(activeReceipt)}
              </pre>
              <div className="flex justify-end gap-2">
                <Button variant="secondary" onClick={() => setActiveReceipt(null)}>
                  Close
                </Button>
                <Button onClick={() => downloadReceipt(activeReceipt)}>
                  <Download className="h-4 w-4" />
                  Download .txt receipt
                </Button>
              </div>
            </div>
          </DialogContent>
        )}
      </Dialog>
    </div>
  );
}
