"use client";

import { useState } from "react";
import { Plus, RefreshCw, Download, Check } from "lucide-react";
import { API_BASE, apiFetch } from "@/lib/api";
import type { Campaign } from "@/lib/types";

export function CampaignsPanel({
  campaigns,
  activeCampaignId,
  onSelectCampaign,
  onRefresh,
}: {
  campaigns: Campaign[];
  activeCampaignId?: number;
  onSelectCampaign: (id: number) => void;
  onRefresh: () => Promise<void>;
}) {
  const [creating, setCreating] = useState(false);
  const [rerankingId, setRerankingId] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [offer, setOffer] = useState("");
  const [industries, setIndustries] = useState("saas, agency, media, ecommerce");
  const [roleKeywords, setRoleKeywords] = useState("founder, ceo, head of marketing, creative director");
  const [negativeKeywords, setNegativeKeywords] = useState("payroll, legal, billing");
  const [msg, setMsg] = useState("");

  async function handleCreate() {
    if (!name.trim()) return;
    try {
      const created = await apiFetch<Campaign>("/api/campaigns", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.trim(),
          offer_summary: offer.trim(),
          description: offer.trim(),
          target_industries: industries.split(",").map((s) => s.trim()).filter(Boolean),
          target_role_keywords: roleKeywords.split(",").map((s) => s.trim()).filter(Boolean),
          negative_role_keywords: negativeKeywords.split(",").map((s) => s.trim()).filter(Boolean),
          target_departments: ["Executive", "Marketing", "Content", "Creative", "Operations"],
        }),
      });
      setName("");
      setOffer("");
      setCreating(false);
      await onRefresh();
      onSelectCampaign(created.id);
      setMsg(`Created "${created.name}" and scored all discovered people.`);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Failed to create campaign");
    }
  }

  async function handleRerank(id: number) {
    setRerankingId(id);
    setMsg("");
    try {
      const res = await apiFetch<{ scores_updated: number }>(`/api/campaigns/${id}/rerank`, { method: "POST" });
      await onRefresh();
      setMsg(`Re-ranked ${res.scores_updated} person-company score(s).`);
    } finally {
      setRerankingId(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-zinc-100">Campaigns & Exports</h2>
          <p className="text-xs text-zinc-400">
            The same researched companies and people can be re-ranked instantly for different offers.
          </p>
        </div>
        <button
          onClick={() => setCreating((v) => !v)}
          className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500"
        >
          <Plus className="h-3.5 w-3.5" /> New Campaign
        </button>
      </div>

      {msg && <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-300">{msg}</div>}

      {creating && (
        <div className="rounded-xl border border-border bg-surface p-5 space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <label className="block">
              <span className="text-xs text-zinc-400">Campaign name</span>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. YouTube Editing Retainers"
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100"
              />
            </label>
            <label className="block">
              <span className="text-xs text-zinc-400">Target industries (comma-separated)</span>
              <input
                value={industries}
                onChange={(e) => setIndustries(e.target.value)}
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100"
              />
            </label>
          </div>
          <label className="block">
            <span className="text-xs text-zinc-400">Offer summary</span>
            <input
              value={offer}
              onChange={(e) => setOffer(e.target.value)}
              placeholder="Short description of what you are selling"
              className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100"
            />
          </label>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <label className="block">
              <span className="text-xs text-zinc-400">Priority role keywords (comma-separated)</span>
              <input
                value={roleKeywords}
                onChange={(e) => setRoleKeywords(e.target.value)}
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100"
              />
            </label>
            <label className="block">
              <span className="text-xs text-zinc-400">Deprioritized keywords</span>
              <input
                value={negativeKeywords}
                onChange={(e) => setNegativeKeywords(e.target.value)}
                className="mt-1 w-full rounded-md border border-border bg-canvas px-3 py-2 text-sm text-zinc-100"
              />
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <button onClick={() => setCreating(false)} className="rounded-md border border-border px-3 py-1.5 text-xs text-zinc-300">
              Cancel
            </button>
            <button onClick={handleCreate} className="rounded-md bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500">
              Create & Score
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {campaigns.map((c) => {
          const active = c.id === activeCampaignId;
          return (
            <div
              key={c.id}
              className={`rounded-xl border p-5 transition ${
                active ? "border-indigo-500/60 bg-indigo-500/5" : "border-border bg-surface"
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-sm font-semibold text-zinc-100">{c.name}</h3>
                    {active && (
                      <span className="inline-flex items-center gap-1 rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] font-medium text-indigo-300">
                        <Check className="h-3 w-3" /> Active
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-zinc-400 mt-1">{c.offer_summary || c.description}</p>
                </div>
              </div>

              <div className="mt-3 flex flex-wrap gap-1.5">
                {Object.entries(c.weights_json || {}).map(([k, v]) => (
                  <span key={k} className="rounded border border-border bg-canvas px-2 py-0.5 text-[10px] font-mono text-zinc-400">
                    {k.replace(/_/g, " ")}: {Math.round(Number(v) * 100)}%
                  </span>
                ))}
              </div>

              <div className="mt-3 text-[11px] text-zinc-500 truncate">
                Roles: {c.target_role_keywords.slice(0, 8).join(", ")}
              </div>

              <div className="mt-4 pt-3 border-t border-border flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => onSelectCampaign(c.id)}
                    className="rounded border border-border px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800"
                  >
                    Use for View
                  </button>
                  <button
                    onClick={() => handleRerank(c.id)}
                    disabled={rerankingId === c.id}
                    className="inline-flex items-center gap-1 rounded border border-border px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                  >
                    <RefreshCw className={`h-3 w-3 ${rerankingId === c.id ? "animate-spin" : ""}`} />
                    Re-rank
                  </button>
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={`${API_BASE}/api/exports/decision-makers.csv?campaign_id=${c.id}`}
                    className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs text-emerald-300 hover:bg-emerald-500/20"
                  >
                    <Download className="h-3 w-3" /> Decision-Makers CSV
                  </a>
                  <a
                    href={`${API_BASE}/api/exports/companies.csv?campaign_id=${c.id}`}
                    className="inline-flex items-center gap-1 rounded border border-border px-2.5 py-1 text-xs text-zinc-300 hover:bg-zinc-800"
                  >
                    <Download className="h-3 w-3" /> Companies CSV
                  </a>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
