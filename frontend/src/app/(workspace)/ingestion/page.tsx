"use client";

import { useRef, useState, type DragEvent } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  FileArchive,
  Search,
  Sparkles,
  UploadCloud,
} from "lucide-react";
import { PlatformIcon, platformTint } from "@/components/brand-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/providers";
import { ACTIVE_PLATFORMS } from "@/lib/api/client";
import type { Platform } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, formatRelativeTime, platformLabel } from "@/lib/utils";

export default function IngestionPage() {
  const {
    data,
    toggleConversationSelected,
    addMockZipConversations,
    indexSelectedConversations,
  } = useWorkspace();
  const { notify } = useToast();
  const inputRef = useRef<HTMLInputElement>(null);

  const [uploadPlatform, setUploadPlatform] = useState<Platform>("telegram");
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [platformFilter, setPlatformFilter] = useState<Platform | "all">("all");
  const [lastIndexSummary, setLastIndexSummary] = useState<string | null>(null);

  const filtered = data.conversations.filter((conv) => {
    const matchesPlatform =
      platformFilter === "all" || conv.platform === platformFilter;
    const q = search.trim().toLowerCase();
    const matchesQuery =
      !q ||
      conv.participant_name.toLowerCase().includes(q) ||
      conv.preview_text.toLowerCase().includes(q);
    return matchesPlatform && matchesQuery;
  });

  const selectedCount = data.conversations.filter(
    (c) => c.is_selected && c.message_count >= 100,
  ).length;

  function processZipFile(file: File | undefined) {
    if (!file) return;
    setUploadError(null);
    if (!file.name.toLowerCase().endsWith(".zip")) {
      setUploadError("Only .zip chat exports are accepted (Telegram, WhatsApp, Instagram, or Messenger).");
      return;
    }

    setProgress(12);
    const tick1 = window.setTimeout(() => setProgress(48), 220);
    const tick2 = window.setTimeout(() => setProgress(82), 480);
    window.setTimeout(() => {
      setProgress(100);
      const mockMsgCount = file.size > 50_000 ? 284 : 76;
      addMockZipConversations(uploadPlatform, file.name, mockMsgCount);
      notify({
        title: "ZIP archive parsed into data_warehouse",
        description:
          mockMsgCount >= 100
            ? `${file.name}: ${mockMsgCount} cleaned messages ready for selection.`
            : `${file.name}: ${mockMsgCount} messages (below the 100-message filter threshold).`,
        variant: mockMsgCount >= 100 ? "success" : "warning",
      });
      window.setTimeout(() => setProgress(null), 500);
      window.clearTimeout(tick1);
      window.clearTimeout(tick2);
    }, 760);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    processZipFile(e.dataTransfer.files[0]);
  }

  function handlePushToRag() {
    const result = indexSelectedConversations();
    if (result.conversations === 0) {
      notify({
        title: "Nothing eligible selected",
        description: "Select at least one conversation with 100+ cleaned messages.",
        variant: "warning",
      });
      return;
    }
    setLastIndexSummary(
      `Simulated POST /rag/index: queued ${result.conversations} conversations (${result.messages} messages) for chunking into Qdrant.`,
    );
    notify({
      title: "Indexing queued (mock mode)",
      description: `${result.conversations} conversations sent to the RAG pipeline contract.`,
      variant: "success",
    });
  }

  return (
    <div className="space-y-6">
      <div>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
          Training Pipeline
        </p>
        <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
          Chat Ingestion & Warehouse
        </h1>
        <p className="mt-1 text-[14px] text-ink-muted">
          Upload exported <code className="font-mono text-[12px]">.zip</code> chats, review cleaned counts in <code className="font-mono text-[12px]">data_warehouse</code>, then pick exactly which conversations teach your persona.
        </p>
      </div>

      {/* Warning banner about 100-message threshold */}
      <div className="flex items-start gap-3 rounded-2xl border border-[#e4cfa1] bg-brass-soft/80 px-4 py-3.5 text-[13px] text-ink">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-brass" />
        <p>
          <strong>Minimum conversation length:</strong> the cleaning step (<code className="font-mono text-[12px]">clean_messages()</code>) drops threads with fewer than <strong>100 messages</strong> so your persona only learns from substantial real conversations.
        </p>
      </div>

      {/* Upload Dropzone */}
      <section className="rounded-2xl border border-line bg-surface p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <FileArchive className="h-4 w-4 text-accent" />
            <h2 className="font-display text-[18px] font-semibold text-ink">
              Upload chat export (.zip)
            </h2>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {ACTIVE_PLATFORMS.map((platform) => (
              <button
                key={platform}
                type="button"
                onClick={() => setUploadPlatform(platform)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-medium transition-colors cursor-pointer",
                  uploadPlatform === platform
                    ? "border-ink bg-ink text-paper"
                    : "border-line bg-paper text-ink-muted hover:bg-surface-2",
                )}
              >
                <PlatformIcon platform={platform} className="h-3.5 w-3.5" />
                {platformLabel(platform)}
              </button>
            ))}
          </div>
        </div>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={handleDrop}
          onClick={() => inputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              inputRef.current?.click();
            }
          }}
          className={cn(
            "flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors cursor-pointer",
            dragging
              ? "border-accent bg-accent-soft/60"
              : "border-line-strong bg-paper hover:border-accent/60 hover:bg-surface-2/50",
          )}
        >
          <UploadCloud className="h-7 w-7 text-accent mb-2.5" />
          <p className="text-[14.5px] font-semibold text-ink">
            Drop your {platformLabel(uploadPlatform)} <code className="font-mono text-[13px]">.zip</code> archive here
          </p>
          <p className="mt-1 text-[12.5px] text-ink-muted max-w-md">
            Or click to browse. Simulated locally in mock mode (<code className="font-mono text-[11.5px]">POST /zip/upload</code>). Sensitive phone numbers &amp; CCP patterns are filtered before storage.
          </p>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            onChange={(e) => processZipFile(e.target.files?.[0])}
          />
        </div>

        {progress !== null && (
          <div className="space-y-1.5">
            <div className="flex justify-between font-mono text-[11.5px] text-ink-muted">
              <span>Parsing & cleaning archive…</span>
              <span>{progress}%</span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-surface-2">
              <div
                className="h-full bg-accent transition-[width] duration-200"
                style={{ width: `${progress}%` }}
              />
            </div>
          </div>
        )}

        {uploadError && (
          <p role="alert" className="rounded-xl border border-[#e7bec2] bg-crimson-soft px-3.5 py-2.5 text-[12.5px] text-crimson">
            {uploadError}
          </p>
        )}
      </section>

      {/* Warehouse conversation selector */}
      <section className="rounded-2xl border border-line bg-surface overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-line p-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-2">
            <Database className="h-4 w-4 text-sage" />
            <div>
              <h2 className="font-display text-[18px] font-semibold text-ink">
                Warehouse Conversations
              </h2>
              <p className="text-[12.5px] text-ink-muted">
                {selectedCount} eligible conversations selected for Qdrant indexing
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter by contact or sample..."
                className="h-9 rounded-xl border border-line-strong bg-paper pl-8 pr-3 text-[12.5px] focus:border-accent w-48 sm:w-56"
              />
            </div>
            <select
              value={platformFilter}
              onChange={(e) => setPlatformFilter(e.target.value as Platform | "all")}
              aria-label="Filter by platform"
              className="h-9 rounded-xl border border-line-strong bg-paper px-3 text-[12.5px] focus:border-accent"
            >
              <option value="all">All platforms</option>
              {ACTIVE_PLATFORMS.map((p) => (
                <option key={p} value={p}>
                  {platformLabel(p)}
                </option>
              ))}
            </select>
            <Button size="sm" onClick={handlePushToRag}>
              <Sparkles className="h-3.5 w-3.5" />
              Push selected to Qdrant
            </Button>
          </div>
        </div>

        {lastIndexSummary && (
          <div className="flex items-center gap-2 border-b border-line bg-sage-soft/75 px-5 py-2.5 text-[12.5px] text-sage">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{lastIndexSummary}</span>
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full min-w-[680px] text-left text-[13px]">
            <thead className="border-b border-line bg-paper font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
              <tr>
                <th className="px-5 py-3 w-12">Use</th>
                <th className="px-4 py-3">Platform</th>
                <th className="px-4 py-3">Conversation</th>
                <th className="px-4 py-3">Sample text</th>
                <th className="px-4 py-3 text-right">Messages</th>
                <th className="px-5 py-3 text-right">Last msg</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {filtered.map((conv) => {
                const eligible = conv.message_count >= 100;
                return (
                  <tr
                    key={conv.conversation_id}
                    className={cn(
                      "transition-colors hover:bg-paper/75",
                      !eligible && "opacity-70",
                    )}
                  >
                    <td className="px-5 py-3.5">
                      <input
                        type="checkbox"
                        checked={conv.is_selected}
                        onChange={() => toggleConversationSelected(conv.conversation_id)}
                        aria-label={`Select conversation with ${conv.participant_name}`}
                        className="h-4 w-4 rounded accent-[#c4502a] cursor-pointer"
                      />
                    </td>
                    <td className="px-4 py-3.5">
                      <span
                        className={cn(
                          "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11.5px] font-medium",
                          platformTint(conv.platform),
                        )}
                      >
                        <PlatformIcon platform={conv.platform} className="h-3.5 w-3.5" />
                        {platformLabel(conv.platform)}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 font-medium text-ink">
                      <p dir="auto">{conv.participant_name}</p>
                      <p className="font-mono text-[11px] text-ink-subtle">
                        {conv.conversation_id}
                      </p>
                    </td>
                    <td className="px-4 py-3.5 max-w-xs">
                      <p dir="auto" className="truncate text-ink-muted">
                        {conv.preview_text}
                      </p>
                    </td>
                    <td className="px-4 py-3.5 text-right font-mono">
                      <Badge tone={eligible ? "sage" : "brass"}>
                        {conv.message_count}
                      </Badge>
                    </td>
                    <td className="px-5 py-3.5 text-right font-mono text-[11.5px] text-ink-subtle">
                      {conv.last_message_at ? formatRelativeTime(conv.last_message_at) : "—"}
                    </td>
                  </tr>
                );
              })}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-5 py-10 text-center text-ink-muted">
                    No warehouse conversations match this filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
