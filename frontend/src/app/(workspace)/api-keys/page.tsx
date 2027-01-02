"use client";

import { useState, type FormEvent } from "react";
import { BookOpen, Code2, Copy, ExternalLink, KeyRound, Plus, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { useToast } from "@/components/providers";
import { API_BASE_URL, USE_MOCKS } from "@/lib/api/client";
import { useWorkspace } from "@/lib/store";
import { cn, formatRelativeTime } from "@/lib/utils";

type SnippetLang = "curl" | "js" | "python";

export default function ApiKeysPage() {
  const { data, createApiKey, revokeApiKey } = useWorkspace();
  const { notify } = useToast();

  const [createOpen, setCreateOpen] = useState(false);
  const [label, setLabel] = useState("");
  const [personaId, setPersonaId] = useState(data.personas[0]?.id ?? "");
  const [revealedSecret, setRevealedSecret] = useState<string | null>(null);
  const [lang, setLang] = useState<SnippetLang>("curl");

  const samplePersonaId =
    personaId || data.personas[0]?.id || "YOUR_PERSONA_ID";

  function handleCreate(e: FormEvent) {
    e.preventDefault();
    if (!USE_MOCKS) {
      notify({
        title: "API key management not connected yet",
        description: "Live API key creation will activate once backend routes are enabled.",
        variant: "info",
      });
      return;
    }
    if (label.trim().length < 2) return;
    const { secret } = createApiKey(label, samplePersonaId);
    setRevealedSecret(secret);
    setLabel("");
    notify({
      title: "API key created",
      description: "Copy your secret now — it will not be shown again.",
      variant: "success",
    });
  }

  async function copyText(text: string, msg: string) {
    try {
      await navigator.clipboard.writeText(text);
      notify({ title: msg, variant: "success" });
    } catch {
      notify({
        title: "Clipboard blocked",
        description: "Select and copy the snippet manually.",
        variant: "warning",
      });
    }
  }

  const snippets: Record<SnippetLang, string> = {
    curl: `curl -X POST "${API_BASE_URL}/api/v1/agents/${samplePersonaId}/generate-reply" \\
  -H "X-API-Key: kifi_live_YOUR_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "messages": [
      { "sender": "user", "text": "Salam khoya, kayen livraison l Oran?", "timestamp": "2026-12-31T21:10:00Z" }
    ]
  }'`,
    js: `const res = await fetch("${API_BASE_URL}/api/v1/agents/${samplePersonaId}/generate-reply", {
  method: "POST",
  headers: {
    "X-API-Key": "kifi_live_YOUR_KEY",
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    messages: [
      { sender: "user", text: "Salam khoya, kayen livraison l Oran?", timestamp: new Date().toISOString() },
    ],
  }),
});
const data = await res.json();
console.log(data.messages_to_send, data.escalated);`,
    python: `import httpx

resp = httpx.post(
    "${API_BASE_URL}/api/v1/agents/${samplePersonaId}/generate-reply",
    headers={"X-API-Key": "kifi_live_YOUR_KEY"},
    json={
        "messages": [
            {"sender": "user", "text": "Salam khoya, kayen livraison l Oran?", "timestamp": "2026-12-31T21:10:00Z"}
        ]
    },
    timeout=30.0,
)
print(resp.json())`,
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-subtle">
            Developer REST Integration
          </p>
          <h1 className="mt-1 font-display text-[30px] font-semibold tracking-[-0.03em] text-ink">
            API Keys
          </h1>
          <p className="mt-1 text-[14px] text-ink-muted">
            Call <code className="font-mono text-[12px]">POST /api/v1/agents/{`{persona_id}`}/generate-reply</code> from your own app or storefront.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <a
            href={`${API_BASE_URL}/docs`}
            target="_blank"
            rel="noopener noreferrer"
          >
            <Button size="sm" variant="secondary" type="button">
              <BookOpen className="h-3.5 w-3.5" />
              Swagger Docs
              <ExternalLink className="h-3 w-3" />
            </Button>
          </a>
          <a
            href={`${API_BASE_URL}/redoc`}
            target="_blank"
            rel="noopener noreferrer"
          >
            <Button size="sm" variant="outline" type="button">
              ReDoc
              <ExternalLink className="h-3 w-3" />
            </Button>
          </a>
          <Dialog
            open={createOpen}
            onOpenChange={(open) => {
              setCreateOpen(open);
              if (!open) setRevealedSecret(null);
            }}
          >
            <DialogTrigger asChild>
              <Button size="sm" disabled={!USE_MOCKS}>
                <Plus className="h-4 w-4" />
                New API key
              </Button>
            </DialogTrigger>
          <DialogContent
            title="Create developer API key"
            description="Secrets are displayed once at creation and stored hashed on the server."
          >
            {revealedSecret ? (
              <div className="space-y-4">
                <div className="rounded-xl border border-[#e4cfa1] bg-brass-soft/80 p-3.5 text-[13px] text-ink">
                  Copy this secret key right now — once you close this dialog it cannot be recovered.
                </div>
                <div className="flex items-center gap-2 rounded-xl border border-line-strong bg-obsidian px-3 py-2.5 text-obsidian-ink min-w-0">
                  <code className="flex-1 min-w-0 truncate font-mono text-[12.5px]">
                    {revealedSecret}
                  </code>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => void copyText(revealedSecret, "Secret copied")}
                  >
                    <Copy className="h-3.5 w-3.5" />
                    Copy
                  </Button>
                </div>
                <div className="flex justify-end">
                  <Button onClick={() => setCreateOpen(false)}>Done</Button>
                </div>
              </div>
            ) : (
              <form onSubmit={handleCreate} className="space-y-4">
                <div className="space-y-1.5">
                  <label htmlFor="key-label" className="text-[13px] font-medium text-ink">
                    Key label
                  </label>
                  <input
                    id="key-label"
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                    dir="auto"
                    placeholder="e.g. Shopify Webhook Bridge"
                    className="h-10 w-full rounded-xl border border-line-strong bg-paper px-3 text-[13.5px] focus:border-accent"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="key-persona" className="text-[13px] font-medium text-ink">
                    Scoped persona
                  </label>
                  <select
                    id="key-persona"
                    value={samplePersonaId}
                    onChange={(e) => setPersonaId(e.target.value)}
                    className="h-10 w-full rounded-xl border border-line-strong bg-paper px-3 text-[13.5px] focus:border-accent"
                  >
                    {data.personas.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex justify-end gap-2 pt-2">
                  <Button type="button" variant="ghost" onClick={() => setCreateOpen(false)}>
                    Cancel
                  </Button>
                  <Button type="submit">Generate key</Button>
                </div>
              </form>
            )}
          </DialogContent>
        </Dialog>
        </div>
      </div>

      {/* Keys Table */}
      <section className="rounded-2xl border border-line bg-surface overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-[13px]">
            <thead className="border-b border-line bg-paper font-mono text-[10.5px] uppercase tracking-[0.12em] text-ink-subtle">
              <tr>
                <th className="px-5 py-3">Label</th>
                <th className="px-4 py-3">Prefix</th>
                <th className="px-4 py-3">Persona</th>
                <th className="px-4 py-3 text-right">30d calls</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-5 py-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.api_keys.map((item) => (
                <tr key={item.id} className="hover:bg-paper/65">
                  <td className="px-5 py-3.5">
                    <div className="flex items-center gap-2 font-semibold text-ink">
                      <KeyRound className="h-3.5 w-3.5 text-ink-subtle" />
                      <span dir="auto">{item.label}</span>
                    </div>
                    <p className="font-mono text-[10.5px] text-ink-subtle">
                      Last used {item.last_used_at ? formatRelativeTime(item.last_used_at) : "never"}
                    </p>
                  </td>
                  <td className="px-4 py-3.5 font-mono text-[12px] text-ink">
                    {item.prefix}
                  </td>
                  <td dir="auto" className="px-4 py-3.5 text-ink-muted">
                    {item.persona_name}
                  </td>
                  <td className="px-4 py-3.5 text-right font-mono text-ink">
                    {item.requests_30d}
                  </td>
                  <td className="px-4 py-3.5">
                    <Badge tone={item.revoked ? "crimson" : "sage"}>
                      {item.revoked ? "Revoked" : "Active"}
                    </Badge>
                  </td>
                  <td className="px-5 py-3.5 text-right">
                    {!item.revoked && (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={!USE_MOCKS}
                        onClick={() => {
                          revokeApiKey(item.id);
                          notify({
                            title: "Key revoked",
                            description: `${item.label} can no longer call generate-reply.`,
                            variant: "warning",
                          });
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-crimson" />
                        Revoke
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
              {data.api_keys.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-5 py-10 text-center text-ink-muted">
                    {USE_MOCKS
                      ? "No API keys created yet."
                      : "No API keys loaded yet — developer key management endpoints are not active on this server yet."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Code snippets */}
      <section className="rounded-2xl border border-obsidian-line bg-obsidian text-obsidian-ink p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Code2 className="h-4 w-4 text-[#e88b69]" />
            <h2 className="font-display text-[17px] font-semibold">
              REST quickstart
            </h2>
          </div>
          <div className="flex items-center gap-2">
            <div className="flex rounded-lg border border-obsidian-line bg-[#181d1a] p-0.5">
              {(["curl", "js", "python"] as const).map((l) => (
                <button
                  key={l}
                  type="button"
                  onClick={() => setLang(l)}
                  className={cn(
                    "rounded-md px-2.5 py-1 font-mono text-[11px] uppercase cursor-pointer",
                    lang === l
                      ? "bg-accent text-surface"
                      : "text-[#9ba8a0] hover:text-obsidian-ink",
                  )}
                >
                  {l}
                </button>
              ))}
            </div>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void copyText(snippets[lang], "Snippet copied")}
            >
              <Copy className="h-3.5 w-3.5" />
              Copy
            </Button>
          </div>
        </div>
        <pre className="overflow-x-auto rounded-xl border border-obsidian-line bg-[#0e1110] p-4 font-mono text-[12px] leading-relaxed text-[#dbe3de]">
          {snippets[lang]}
        </pre>
      </section>

      {/* Endpoint Payload & Response Contract Reference */}
      <section className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-2xl border border-line bg-surface p-5 space-y-2.5">
          <p className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-subtle">
            Request Contract · GenerateReplyRequest
          </p>
          <pre className="overflow-x-auto rounded-xl border border-line bg-paper p-3.5 font-mono text-[11.5px] leading-relaxed text-ink">
{`{
  "message": "Salam khoya?",           // or "messages": [{ sender, text, timestamp }]
  "contact_id": "tg_901",              // optional thread key (120s burst debounce)
  "mode": "live_reply",                // "live_reply" | "playground" | "summarize"
  "metadata": { "platform": "telegram" }
}`}
          </pre>
        </div>
        <div className="rounded-2xl border border-line bg-surface p-5 space-y-2.5">
          <p className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-subtle">
            Response Contract · GenerateReplyResponse
          </p>
          <pre className="overflow-x-auto rounded-xl border border-line bg-paper p-3.5 font-mono text-[11.5px] leading-relaxed text-ink">
{`{
  "persona_id": "${samplePersonaId}",
  "request_id": "req_...",
  "confidence_score": 0.91,
  "escalated": false,
  "escalation_reason": null,
  "messages_to_send": ["Wa3likoum salam khoya!", "Labas?"],
  "tokens_used": 94
}`}
          </pre>
        </div>
      </section>
    </div>
  );
}
