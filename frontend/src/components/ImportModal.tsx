"use client";

import { useRef, useState } from "react";
import { Upload, X, Play, FileSpreadsheet } from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { Campaign } from "@/lib/types";

export function ImportModal({
  open,
  campaigns,
  activeCampaignId,
  onClose,
  onSubmitted,
}: {
  open: boolean;
  campaigns: Campaign[];
  activeCampaignId?: number;
  onClose: () => void;
  onSubmitted: () => void;
}) {
  const [text, setText] = useState("posthog.com\nlinear.app\ncal.com");
  const [batchName, setBatchName] = useState("Discovery Batch");
  const [campaignId, setCampaignId] = useState<number | undefined>(activeCampaignId);
  const [runSearch, setRunSearch] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  if (!open) return null;

  async function submit() {
    setBusy(true);
    setError("");
    try {
      if (file) {
        const fd = new FormData();
        fd.append("file", file);
        fd.append("batch_name", batchName || file.name);
        if (campaignId || activeCampaignId) fd.append("campaign_id", String(campaignId || activeCampaignId));
        fd.append("run_search", String(runSearch));
        await apiFetch("/api/imports/csv", { method: "POST", body: fd });
      } else {
        const domains = text
          .split(/[\n,;]+/)
          .map((s) => s.trim())
          .filter(Boolean);
        await apiFetch("/api/imports/domains", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            domains,
            batch_name: batchName || "Manual Paste",
            campaign_id: campaignId || activeCampaignId,
            run_search: runSearch,
          }),
        });
      }
      setFile(null);
      onSubmitted();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div
        className="w-full max-w-lg rounded-xl border border-border bg-surface p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-base font-semibold text-zinc-100">Import Company Domains</h2>
            <p className="text-xs text-zinc-400">Upload a CSV / Google Sheet export or paste domains directly.</p>
          </div>
          <button onClick={onClose} className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="text-xs text-zinc-400">Batch name</span>
              <input
                value={batchName}
                onChange={(e) => setBatchName(e.target.value)}
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100 focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <label className="block">
              <span className="text-xs text-zinc-400">Scoring campaign</span>
              <select
                value={campaignId || activeCampaignId || ""}
                onChange={(e) => setCampaignId(Number(e.target.value))}
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100 focus:border-indigo-500 focus:outline-none"
              >
                {campaigns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div
            onClick={() => inputRef.current?.click()}
            className="cursor-pointer rounded-lg border border-dashed border-zinc-700 bg-elevated/40 p-4 text-center hover:border-indigo-500/60 transition"
          >
            <input
              ref={inputRef}
              type="file"
              accept=".csv,text/csv"
              className="hidden"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
            />
            {file ? (
              <div className="flex items-center justify-center gap-2 text-sm text-emerald-300">
                <FileSpreadsheet className="h-4 w-4" />
                <span>{file.name}</span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setFile(null);
                  }}
                  className="text-xs text-zinc-400 hover:text-zinc-200 underline ml-2"
                >
                  clear
                </button>
              </div>
            ) : (
              <div className="flex flex-col items-center gap-1 text-zinc-400">
                <Upload className="h-5 w-5 text-zinc-500" />
                <div className="text-xs">Click to upload CSV (auto-detects domain/website/url column)</div>
              </div>
            )}
          </div>

          {!file && (
            <label className="block">
              <span className="text-xs text-zinc-400">Or paste domains (one per line)</span>
              <textarea
                rows={5}
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="linear.app&#10;posthog.com&#10;cal.com"
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 font-mono text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none"
              />
            </label>
          )}

          <label className="flex items-center gap-2 text-xs text-zinc-300 cursor-pointer">
            <input
              type="checkbox"
              checked={runSearch}
              onChange={(e) => setRunSearch(e.target.checked)}
              className="rounded border-zinc-700 bg-canvas"
            />
            Include broader public-web search (uses local SearXNG or Serper if configured)
          </label>

          {error && <div className="text-xs text-rose-400">{error}</div>}

          <div className="flex justify-end gap-2 pt-2">
            <button
              onClick={onClose}
              className="rounded-md border border-border px-3.5 py-2 text-xs font-medium text-zinc-300 hover:bg-zinc-800"
            >
              Cancel
            </button>
            <button
              onClick={submit}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {busy ? "Queueing..." : "Start Research Pipeline"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
