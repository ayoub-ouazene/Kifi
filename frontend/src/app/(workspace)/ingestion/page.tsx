"use client";

import { useEffect, useRef, useState, type DragEvent } from "react";
import Link from "next/link";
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
import { ACTIVE_PLATFORMS, USE_MOCKS } from "@/lib/api/client";
import type { Platform } from "@/lib/api/types";
import { useWorkspace } from "@/lib/store";
import { cn, formatBytes, formatRelativeTime, platformLabel } from "@/lib/utils";

const MAX_ZIP_BYTES = 100 * 1024 * 1024; // 100 MB

export default function IngestionPage() {
  const {
    data,
    activePersonaId,
    setActivePersonaId,
    toggleConversationSelected,
    uploadZipFile,
    indexSelectedConversations,
  } = useWorkspace();
  const { notify } = useToast();
  const inputRef = useRef<HTMLInputElement>(null);

  const activePersona =
    data.personas.find((p) => p.id === activePersonaId) ?? data.personas[0];

  const [uploadPlatform, setUploadPlatform] = useState<Platform>("telegram");
  const [ownerName, setOwnerName] = useState(() => data.user.name.trim() || "Me");
  const [dragging, setDragging] = useState(false);
  const [uploadStage, setUploadStage] = useState<string | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadWarnings, setUploadWarnings] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [platformFilter, setPlatformFilter] = useState<Platform | "all">("all");
  const [indexing, setIndexing] = useState(false);
  const [lastIndexSummary, setLastIndexSummary] = useState<string | null>(null);

  useEffect(() => {
    const cleanName = data.user.name.trim();
    if (cleanName && ownerName === "Me") {
      setOwnerName(cleanName);
    }
  }, [data.user.name, ownerName]);

  const filtered = data.conversations.filter((conv) => {
    const matchesPlatform =
      platformFilter === "all" || conv.platform === platformFilter;
    const q = search.trim().toLowerCase();
    const matchesQuery =
      !q ||
      conv.participant_name.toLowerCase().includes(q) ||
      conv.conversation_id.toLowerCase().includes(q) ||
      conv.preview_text.toLowerCase().includes(q);
    return matchesPlatform && matchesQuery;
  });

  const selectedCount = data.conversations.filter(
    (c) => c.is_selected && c.message_count >= 100,
  ).length;

  async function processZipFile(file: File | undefined) {
    if (!file) return;
    setUploadError(null);
    setUploadWarnings([]);
    if (!file.name.toLowerCase().endsWith(".zip")) {
      setUploadError(
        "Only .zip chat exports are accepted (WhatsApp, Telegram, Instagram, or Messenger).",
      );
      return;
    }
    if (file.size > MAX_ZIP_BYTES) {
      setUploadError(
        `This file is ${formatBytes(file.size)}, which exceeds the 100 MB upload limit. Export your chat without media (text only) so only messages are archived, then try again.`,
      );
      return;
    }
    if (!USE_MOCKS && !activePersonaId) {
      setUploadError("Create or select a persona first before uploading a ZIP archive.");
      return;
    }

    setUploadStage("Uploading ZIP archive…");
    setProgress(35);
    const stageTimer = window.setTimeout(() => {
      setUploadStage("Cleaning & saving conversations…");
      setProgress(70);
    }, 900);
    try {
      const res = await uploadZipFile(
        activePersonaId || "mock-persona",
        ownerName.trim() || "Me",
        file,
        uploadPlatform,
      );
      setUploadStage("Done");
      setProgress(100);
      setUploadWarnings(res.warnings ?? []);
      notify({
        title: "ZIP archive processed",
        description: `Saved ${res.conversations_saved} conversations (${res.messages_saved} cleaned messages).`,
        variant: res.conversations_saved > 0 ? "success" : "warning",
      });
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "ZIP upload failed.");
    } finally {
      window.clearTimeout(stageTimer);
      window.setTimeout(() => {
        setProgress(null);
        setUploadStage(null);
      }, 450);
    }
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    void processZipFile(e.dataTransfer.files[0]);
  }

  async function handleToggleSelection(conversationId: string) {
    try {
      await toggleConversationSelected(conversationId);
    } catch (err) {
      notify({
        title: "Could not update selection",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    }
  }

  async function handlePushToRag() {
    if (selectedCount === 0) {
      notify({
        title: "Nothing eligible selected",
        description: "Select at least one conversation with 100+ messages.",
        variant: "warning",
      });
      return;
    }
    setIndexing(true);
    try {
      const result = await indexSelectedConversations();
      if (result.warnings?.length) {
        setUploadWarnings(result.warnings);
      }
      const chunkNote =
        result.chunks_created !== undefined
          ? ` — ${result.chunks_created} chunks generated (${result.persona_status ?? "pending"})`
          : "";
      setLastIndexSummary(
        `Queued & processed ${result.conversations} conversations (${result.messages} messages)${chunkNote}.`,
      );
      notify({
        title: USE_MOCKS ? "Indexing simulated (demo mode)" : "Indexing job finished",
        description: `${result.conversations} conversations processed.`,
        variant: "success",
      });
    } catch (err) {
      notify({
        title: "Indexing failed",
        description: err instanceof Error ? err.message : "Request failed",
        variant: "error",
      });
    } finally {
      setIndexing(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
            Training Pipeline
          </p>
          <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
            Chat Ingestion &amp; Archive
          </h1>
          <p className="mt-1 text-[14px] text-ink-muted">
            Upload exported <code className="font-mono text-[12px]">.zip</code> chats, review saved threads, and pick which conversations teach your persona.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="ingestion-persona" className="text-[12px] text-ink-muted">
            Target persona:
          </label>
          {data.personas.length > 0 ? (
            <select
              id="ingestion-persona"
              value={activePersona?.id ?? ""}
              onChange={(e) => setActivePersonaId(e.target.value)}
              dir="auto"
              className="h-9 rounded-xl border border-line-strong bg-surface px-3 text-[12.5px] font-medium text-ink focus:border-accent"
            >
              {data.personas.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.status})
                </option>
              ))}
            </select>
          ) : (
            <Link href="/personas">
              <Button size="sm" variant="outline">Create persona first</Button>
            </Link>
          )}
        </div>
      </div>

      {/* Size limit & export guidance banner */}
      <div className="flex items-start gap-3 rounded-2xl border border-[#e4cfa1] bg-brass-soft/80 px-4 py-3.5 text-[13px] text-ink">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-brass" />
        <div className="space-y-1">
          <p>
            <strong>Keep exports under 100 MB (without media):</strong> Kifi only reads text chats (WhatsApp <code className="font-mono text-[12px]">.txt</code>, Telegram / Instagram / Messenger <code className="font-mono text-[12px]">.json</code>). Always choose <em>Without media</em> when exporting so photos and videos do not inflate your <code className="font-mono text-[12px]">.zip</code>.
          </p>
          <p className="text-[12.5px] text-ink-muted">
            Each imported thread needs at least <strong>100 messages</strong> so the automatic cleaning filter extracts at least <strong>10 quality reply pairs</strong> for persona verification.
          </p>
        </div>
      </div>

      {/* Upload Dropzone */}
      <section className="rounded-2xl border border-line bg-surface p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <FileArchive className="h-4 w-4 text-accent" />
            <h2 className="font-display text-[18px] font-semibold text-ink">
              Upload chat export (.zip)
            </h2>
            <Badge tone="neutral" className="font-mono text-[10.5px]">Max 100 MB</Badge>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="export-owner-name" className="text-[12px] text-ink-muted">
              Your name in export:
            </label>
            <input
              id="export-owner-name"
              value={ownerName}
              onChange={(e) => setOwnerName(e.target.value)}
              dir="auto"
              placeholder="Exactly as shown in chat"
              aria-label="Your display name in the chat export"
              className="h-8 rounded-lg border border-line-strong bg-paper px-2.5 text-[12.5px] w-44 focus:border-accent"
            />
            {USE_MOCKS ? (
              ACTIVE_PLATFORMS.map((platform) => (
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
              ))
            ) : (
              <Badge tone="sage">Auto-detects Telegram, WhatsApp, IG, Messenger</Badge>
            )}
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
          aria-label="Upload chat export ZIP archive (max 100 MB)"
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
            {USE_MOCKS
              ? `Drop your ${platformLabel(uploadPlatform)} .zip archive here`
              : "Drop your chat export .zip archive here"}
          </p>
          <p className="mt-1 text-[12.5px] text-ink-muted max-w-md">
            Click to browse or drag and drop a text-only <code className="font-mono text-[11.5px]">.zip</code> export (up to 100 MB).
          </p>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            onChange={(e) => void processZipFile(e.target.files?.[0])}
          />
        </div>

        {progress !== null && (
          <div className="space-y-1.5">
            <div className="flex justify-between font-mono text-[11.5px] text-ink-muted">
              <span>{uploadStage ?? "Processing archive…"}</span>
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

        {uploadWarnings.length > 0 && (
          <div className="rounded-xl border border-[#e4cfa1] bg-brass-soft/80 px-4 py-3 text-[12.5px] text-ink space-y-1">
            {uploadWarnings.map((w) => (
              <p key={w} className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brass" />
                <span>{w}</span>
              </p>
            ))}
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
                Saved Conversations
              </h2>
              <p className="text-[12.5px] text-ink-muted">
                {selectedCount} eligible conversations selected for training
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                dir="auto"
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
            <Button size="sm" disabled={indexing || selectedCount === 0} onClick={() => void handlePushToRag()}>
              <Sparkles className="h-3.5 w-3.5" />
              {indexing ? "Indexing..." : "Train AI from selected"}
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
                        onChange={() => void handleToggleSelection(conv.conversation_id)}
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
                    {data.conversations.length === 0
                      ? "No conversations uploaded yet. Upload a .zip chat export above to get started."
                      : "No conversations match this filter."}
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
