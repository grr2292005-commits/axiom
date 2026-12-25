"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FileSearch,
  Globe,
  Loader2,
  Mail,
  RefreshCw,
  Search,
  User,
  Cpu,
} from "lucide-react";
import { API_BASE, apiFetch, formatShortDate, scoreColor } from "@/lib/api";
import type {
  LookupPerson,
  LookupResults,
  LookupStartResponse,
  LookupStatusResponse,
} from "@/lib/types";
import { EmailTypeBadge, PriorityBadge, StatusBadge, VerificationBadge } from "./badges";

const PIPELINE_STEPS = [
  { key: "normalizing_domain", label: "Resolve domain & robots.txt" },
  { key: "crawling_official_site", label: "Crawling official pages" },
  { key: "searching_public_web", label: "Searching web & LinkedIn snippets" },
  { key: "extracting_entities", label: "Extracting company & people" },
  { key: "inferring_patterns", label: "Checking email patterns" },
  { key: "verifying_emails", label: "Verifying emails (MX / DNS)" },
  { key: "scoring_decision_makers", label: "Scoring decision-makers" },
];

const STAGE_ORDER: Record<string, number> = {
  queued: 0,
  normalizing_domain: 0,
  crawling_official_site: 1,
  searching_public_web: 2,
  extracting_entities: 3,
  inferring_patterns: 4,
  verifying_emails: 5,
  scoring_decision_makers: 6,
  done: 7,
};

function getInitials(name: string): string {
  const parts = (name || "?").trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function SearchLookupView({
  activeCampaignId,
  recentDomains,
  firecrawlAvailable = false,
  searchAvailable = false,
  onSelectPerson,
  onSelectCompany,
  onDataUpdated,
}: {
  activeCampaignId?: number;
  recentDomains: string[];
  firecrawlAvailable?: boolean;
  searchAvailable?: boolean;
  onSelectPerson: (personId: number) => void;
  onSelectCompany: (companyId: number) => void;
  onDataUpdated: () => void;
}) {
  const [domain, setDomain] = useState("");
  const [personName, setPersonName] = useState("");
  const [forceRefresh, setForceRefresh] = useState(false);
  const [runSearch, setRunSearch] = useState(searchAvailable);

  useEffect(() => {
    if (searchAvailable) setRunSearch(true);
  }, [searchAvailable]);

  const [activeJob, setActiveJob] = useState<LookupStatusResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<LookupResults | null>(null);
  const [copiedEmail, setCopiedEmail] = useState<string | null>(null);
  const [isCached, setIsCached] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);

  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  };

  useEffect(() => {
    return () => stopPolling();
  }, []);

  // Re-fetch cached results when user switches active campaign
  useEffect(() => {
    if (!results || activeJob) return;
    const params = new URLSearchParams({ domain: results.company.canonical_domain });
    if (results.query.person_name) params.set("person_name", results.query.person_name);
    if (activeCampaignId) params.set("campaign_id", String(activeCampaignId));
    apiFetch<LookupResults>(`/api/lookup/results?${params.toString()}`)
      .then((updated) => setResults(updated))
      .catch(() => {});
  }, [activeCampaignId]);

  async function runLookup(targetDomain: string, targetName: string, refresh = false) {
    const trimmed = targetDomain.trim();
    if (!trimmed) {
      setError("Enter a company domain like cal.com, posthog.com, or linear.app");
      return;
    }
    stopPolling();
    setSubmitting(true);
    setError("");
    setIsCached(false);
    setResults(null);
    setActiveJob(null);
    setElapsedSec(0);

    try {
      const start = await apiFetch<LookupStartResponse>("/api/lookup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          domain: trimmed,
          person_name: targetName.trim() || null,
          campaign_id: activeCampaignId,
          force_refresh: refresh,
          run_search: runSearch,
        }),
      });

      if (start.status === "cached" && start.results) {
        setResults(start.results);
        setIsCached(true);
        setSubmitting(false);
        return;
      }

      if (start.job_id) {
        const jobId = start.job_id;
        setActiveJob({
          job_id: jobId,
          domain: start.domain,
          status: "queued",
          stage: "queued",
          provider: "auto",
          pages_crawled: 0,
          people_found: 0,
          emails_discovered: 0,
          emails_inferred: 0,
          duration_ms: 0,
          error_message: "",
          logs: [],
          results: null,
        });

        const startedAt = Date.now();
        timerRef.current = setInterval(() => {
          setElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
        }, 500);

        pollRef.current = setInterval(async () => {
          try {
            const p = new URLSearchParams();
            if (targetName.trim()) p.set("person_name", targetName.trim());
            if (activeCampaignId) p.set("campaign_id", String(activeCampaignId));
            const st = await apiFetch<LookupStatusResponse>(
              `/api/lookup/status/${jobId}?${p.toString()}`
            );
            setActiveJob(st);
            if (st.status === "complete" || st.status === "partial") {
              stopPolling();
              setSubmitting(false);
              if (st.results) {
                setResults(st.results);
              }
              setActiveJob(null);
              onDataUpdated();
            } else if (st.status === "failed") {
              stopPolling();
              setSubmitting(false);
              setError(st.error_message || "Research failed for this domain.");
            }
          } catch (e) {
            stopPolling();
            setSubmitting(false);
            setError(e instanceof Error ? e.message : "Lost connection while polling lookup status.");
          }
        }, 1200);
      }
    } catch (e) {
      setSubmitting(false);
      setError(e instanceof Error ? e.message : "Lookup failed.");
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    runLookup(domain, personName, forceRefresh);
  }

  function handleCopy(addr: string) {
    navigator.clipboard?.writeText(addr).catch(() => {});
    setCopiedEmail(addr);
    setTimeout(() => setCopiedEmail((curr) => (curr === addr ? null : curr)), 1600);
  }

  const quickChips = recentDomains.length > 0
    ? recentDomains.slice(0, 5)
    : ["cal.com", "posthog.com", "linear.app"];

  const isLoading = submitting || Boolean(activeJob && (activeJob.status === "queued" || activeJob.status === "running"));
  const currentStepIdx = activeJob ? (STAGE_ORDER[activeJob.stage] ?? 0) : 0;

  return (
    <div className={`space-y-8 ${!results && !isLoading ? "pt-6 md:pt-12" : "pt-2"}`}>
      {/* HERO SEARCH */}
      <div className={`mx-auto transition-all duration-300 ${!results && !isLoading ? "max-w-3xl text-center" : "max-w-5xl"}`}>
        {!results && !isLoading && (
          <div className="mb-7 space-y-2.5">
            <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/30 bg-indigo-500/10 px-3 py-1 text-[11px] font-medium text-indigo-300">
              <svg viewBox="0 0 24 24" className="h-3.5 w-3.5" fill="none" aria-hidden="true">
                <path d="M12 3L4 20H8.2L12 11.2L15.8 20H20L12 3Z" fill="#a5b4fc" />
                <path d="M9.4 15.6H14.6" stroke="#818cf8" strokeWidth="2.2" strokeLinecap="round" />
              </svg>
              Axiom · Evidence-backed decision-maker intelligence
            </div>
            <h1 className="text-3xl md:text-4xl font-semibold tracking-tight text-zinc-100">
              Find verified decision-makers
            </h1>
            <p className="text-sm text-zinc-400 max-w-xl mx-auto">
              Enter any company domain and optionally a person’s name. Axiom researches official pages and public web sources, runs full email verification, ranks true decision-makers first, and cites every source URL.
            </p>
          </div>
        )}

        {/* Hunter-style unified search bar */}
        <form
          onSubmit={handleSubmit}
          className="rounded-2xl border border-zinc-800 bg-surface p-2 shadow-[0_0_0_1px_rgba(255,255,255,0.02),0_12px_40px_rgba(0,0,0,0.45)] focus-within:border-indigo-500/60 transition"
        >
          <div className="flex flex-col md:flex-row items-stretch md:items-center gap-2">
            {/* Domain input */}
            <div className="flex-1 flex items-center gap-2.5 px-3.5 py-2.5 min-w-0">
              <Globe className="h-4 w-4 text-zinc-500 shrink-0" />
              <input
                type="text"
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
                placeholder="Company domain (e.g. cal.com or linear.app)"
                className="w-full bg-transparent text-sm text-zinc-100 placeholder:text-zinc-500 focus:outline-none font-mono"
                autoComplete="off"
                spellCheck={false}
              />
            </div>

            <div className="hidden md:block h-8 w-px bg-zinc-800 shrink-0" />
            <div className="block md:hidden h-px w-full bg-zinc-800" />

            {/* Optional person name input */}
            <div className="md:w-64 flex items-center gap-2.5 px-3.5 py-2.5 min-w-0">
              <User className="h-4 w-4 text-zinc-500 shrink-0" />
              <input
                type="text"
                value={personName}
                onChange={(e) => setPersonName(e.target.value)}
                placeholder="Person name (optional)"
                className="w-full bg-transparent text-sm text-zinc-100 placeholder:text-zinc-500 focus:outline-none"
                autoComplete="off"
              />
            </div>

            {/* Big Find Button */}
            <button
              type="submit"
              disabled={isLoading}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:bg-indigo-600/60 px-6 py-3 text-sm font-semibold text-white transition shrink-0 min-w-[132px]"
            >
              {isLoading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Searching...
                </>
              ) : (
                <>
                  <Search className="h-4 w-4" />
                  Find
                </>
              )}
            </button>
          </div>
        </form>

        {/* Quick chips + subtle options */}
        <div className={`mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-zinc-500 ${!results && !isLoading ? "justify-center" : "justify-between px-1"}`}>
          <div className="flex flex-wrap items-center gap-1.5">
            <span>Try:</span>
            {quickChips.map((chip) => (
              <button
                key={chip}
                type="button"
                onClick={() => {
                  setDomain(chip);
                  runLookup(chip, personName, false);
                }}
                className="rounded-md border border-zinc-800 bg-elevated/70 hover:border-indigo-500/50 hover:text-zinc-200 px-2 py-0.5 font-mono text-[11px] text-zinc-400 transition"
              >
                {chip}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-4 text-[11px]">
            <label className="inline-flex items-center gap-1.5 cursor-pointer hover:text-zinc-300">
              <input
                type="checkbox"
                checked={forceRefresh}
                onChange={(e) => setForceRefresh(e.target.checked)}
                className="rounded border-zinc-700 bg-canvas accent-indigo-500"
              />
              Re-crawl fresh
            </label>
            <label className="inline-flex items-center gap-1.5 cursor-pointer hover:text-zinc-300">
              <input
                type="checkbox"
                checked={runSearch}
                onChange={(e) => setRunSearch(e.target.checked)}
                className="rounded border-zinc-700 bg-canvas accent-indigo-500"
              />
              Include web search
            </label>
          </div>
        </div>
      </div>

      {/* ERROR */}
      {error && (
        <div className="mx-auto max-w-5xl rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200 flex items-center gap-2.5">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {/* LIVE PROGRESS STEPPER */}
      {isLoading && activeJob && (
        <div className="mx-auto max-w-3xl rounded-2xl border border-border bg-surface p-6 space-y-5">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="h-9 w-9 rounded-lg bg-indigo-500/15 border border-indigo-500/30 flex items-center justify-center">
                <Loader2 className="h-4 w-4 text-indigo-400 animate-spin" />
              </div>
              <div>
                <div className="text-sm font-semibold text-zinc-100">
                  Researching <span className="font-mono text-indigo-300">{activeJob.domain}</span>
                </div>
                <div className="text-xs text-zinc-400">
                  Provider: <span className="font-mono text-zinc-300">{activeJob.provider}</span> · Elapsed{" "}
                  <span className="font-mono text-zinc-300">{elapsedSec}s</span>
                </div>
              </div>
            </div>
            <StatusBadge status={activeJob.status} />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {PIPELINE_STEPS.map((step, idx) => {
              const done = idx < currentStepIdx;
              const active = idx === currentStepIdx;
              return (
                <div
                  key={step.key}
                  className={`flex items-center gap-2.5 rounded-lg border px-3 py-2 text-xs transition ${
                    done
                      ? "border-emerald-500/30 bg-emerald-500/5 text-emerald-300"
                      : active
                      ? "border-indigo-500/50 bg-indigo-500/10 text-zinc-100"
                      : "border-border/60 bg-canvas/50 text-zinc-500"
                  }`}
                >
                  {done ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                  ) : active ? (
                    <Loader2 className="h-3.5 w-3.5 text-indigo-400 animate-spin shrink-0" />
                  ) : (
                    <span className="h-2 w-2 rounded-full bg-zinc-700 ml-0.5 mr-1 shrink-0" />
                  )}
                  <span>{step.label}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* RESULTS VIEW (Hunter-style clean layout) */}
      {results && !isLoading && (
        <div className="mx-auto max-w-5xl space-y-5">
          {/* Company Overview Card */}
          <div className="rounded-2xl border border-border bg-surface p-5">
            <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
              <div className="flex items-start gap-3.5 min-w-0">
                <div className="h-11 w-11 rounded-xl bg-gradient-to-br from-indigo-500/25 to-zinc-800 border border-indigo-500/30 flex items-center justify-center font-semibold text-indigo-200 text-sm shrink-0">
                  {getInitials(results.company.name)}
                </div>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-semibold text-zinc-100">{results.company.name}</h2>
                    <a
                      href={results.company.website_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 font-mono text-xs text-indigo-400 hover:underline"
                    >
                      {results.company.canonical_domain} <ExternalLink className="h-3 w-3" />
                    </a>
                    <StatusBadge status={results.company.research_status} />
                    {results.extraction_method === "llm_local" ? (
                      <span className="rounded border border-emerald-500/35 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-mono text-emerald-300">
                        Local Qwen LLM
                      </span>
                    ) : results.extraction_method === "llm_openrouter" ? (
                      <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-mono text-sky-300">
                        OpenRouter LLM
                      </span>
                    ) : (
                      <span className="rounded border border-zinc-700 bg-zinc-800/70 px-1.5 py-0.5 text-[10px] font-mono text-zinc-400">
                        Heuristic fallback
                      </span>
                    )}
                    {isCached && (
                      <span className="rounded border border-zinc-700 bg-zinc-800/70 px-1.5 py-0.5 text-[10px] font-mono text-zinc-400">
                        cached
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-zinc-400 mt-1 leading-relaxed max-w-2xl">
                    {results.company.summary || "No public company description extracted."}
                  </p>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 mt-2.5 text-[11px] text-zinc-400">
                    <span>
                      Industry: <strong className="text-zinc-200">{results.company.industry}</strong>
                    </span>
                    <span>
                      Model: <strong className="text-zinc-200">{results.company.business_model}</strong>
                    </span>
                    {results.company.location && (
                      <span>
                        Location: <strong className="text-zinc-200">{results.company.location}</strong>
                      </span>
                    )}
                    <span>
                      Sources: <strong className="font-mono text-zinc-200">{results.company.sources_count}</strong>
                    </span>
                    <span className="font-mono text-zinc-500">
                      Updated {formatShortDate(results.company.last_researched_at)}
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <button
                  onClick={() => runLookup(results.company.canonical_domain, personName, true)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900"
                >
                  <RefreshCw className="h-3.5 w-3.5" /> Refresh
                </button>
                <button
                  onClick={() => onSelectCompany(results.company.id)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900"
                >
                  Company Intel →
                </button>
                <a
                  href={`${API_BASE}/api/exports/decision-makers.csv${activeCampaignId ? `?campaign_id=${activeCampaignId}` : ""}`}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900"
                >
                  <Download className="h-3.5 w-3.5" /> CSV
                </a>
              </div>
            </div>

            {/* Bottom strip: Email Pattern + Tech Signals */}
            <div className="mt-4 pt-3.5 border-t border-border/80 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[11px] uppercase tracking-wider text-zinc-500">Email Pattern:</span>
                {results.email_patterns.length > 0 ? (
                  <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[11px] text-emerald-300">
                    {results.email_patterns[0].pattern}@{results.company.canonical_domain}
                    <span className="text-emerald-400/70">
                      ({results.email_patterns[0].support_count}/{results.email_patterns[0].total_samples} verified samples)
                    </span>
                  </span>
                ) : (
                  <span className="text-[11px] text-zinc-400">
                    Not confirmed yet (requires ≥ 2 discovered personal emails)
                  </span>
                )}
              </div>

              {results.company.tech_signals.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <Cpu className="h-3 w-3 text-zinc-500" />
                  {results.company.tech_signals.slice(0, 6).map((t) => (
                    <span
                      key={t}
                      className="rounded border border-zinc-800 bg-canvas px-1.5 py-0.5 text-[10px] font-mono text-zinc-400"
                    >
                      {t}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Person name search feedback banner */}
          {results.query.person_name && (
            results.person_not_found ? (
              <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200 flex items-center gap-2.5">
                <AlertCircle className="h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  We couldn’t verify <strong className="text-amber-100">“{results.query.person_name}”</strong> on the public pages crawled for{" "}
                  <span className="font-mono">{results.company.canonical_domain}</span>. Showing all discovered decision-makers and public addresses below.
                  Try enabling <strong>Include web search</strong> to look beyond the official site.
                </span>
              </div>
            ) : (
              <div className="rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-xs text-indigo-200 flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-indigo-400" />
                <span>
                  Highlighted matching result(s) for <strong className="text-white">“{results.query.person_name}”</strong> at the top. Other relevant people at {results.company.name} are shown below.
                </span>
              </div>
            )
          )}

          {/* Decision-Makers List (Hunter-style rows) */}
          <div className="rounded-2xl border border-border bg-surface overflow-hidden">
            <div className="px-5 py-3.5 border-b border-border flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-zinc-100">
                  Decision-Makers & People ({results.stats.people_count})
                </h3>
                <p className="text-[11px] text-zinc-500">
                  Ranked for <span className="text-zinc-300">{results.campaign?.name || "active campaign"}</span> ·{" "}
                  {results.stats.discovered_personal} discovered · {results.stats.inferred_personal} inferred
                </p>
              </div>
            </div>

            {results.decision_makers.length === 0 ? (
              <div className="p-8 text-center space-y-3">
                <div className="text-sm font-medium text-zinc-200">
                  No people discovered yet for <span className="font-mono">{results.company.canonical_domain}</span>
                </div>
                <p className="text-xs text-zinc-400 max-w-xl mx-auto leading-relaxed">
                  Checked via{" "}
                  <span className="font-mono text-zinc-300">
                    {results.providers_used?.length ? results.providers_used.join(" + ") : "HTTP crawler"}
                  </span>{" "}
                  across {results.company.sources_count} source(s). Some sites hide staff names behind JavaScript, PDFs, or external directories like LinkedIn.
                </p>
                <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                  <button
                    onClick={() => {
                      setRunSearch(true);
                      runLookup(results.company.canonical_domain, personName, true);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 px-3.5 py-2 text-xs font-medium text-white transition"
                  >
                    <Search className="h-3.5 w-3.5" />
                    Re-run Fresh with Web Search
                  </button>
                  {!firecrawlAvailable && (
                    <span className="text-[11px] text-amber-300/90 border border-amber-500/30 bg-amber-500/10 rounded-lg px-3 py-1.5">
                      Tip: start Firecrawl (port 3002) for JS rendering
                    </span>
                  )}
                  {!searchAvailable && (
                    <span className="text-[11px] text-amber-300/90 border border-amber-500/30 bg-amber-500/10 rounded-lg px-3 py-1.5">
                      Tip: start SearXNG (port 8080) for multi-source search
                    </span>
                  )}
                </div>
              </div>
            ) : (
              <div className="divide-y divide-border/70">
                {results.decision_makers.map((p) => (
                  <PersonResultRow
                    key={p.person_id}
                    person={p}
                    copiedEmail={copiedEmail}
                    onCopy={handleCopy}
                    onViewEvidence={() => onSelectPerson(p.person_id)}
                  />
                ))}
              </div>
            )}
          </div>

          {/* External Web Mentions & Profiles (from SearXNG / Serper) */}
          {results.external_mentions && results.external_mentions.length > 0 && (
            <div className="rounded-2xl border border-border bg-surface p-5 space-y-3">
              <div>
                <h3 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
                  <Globe className="h-4 w-4 text-indigo-400" />
                  External Web Mentions & Profiles ({results.external_mentions.length})
                </h3>
                <p className="text-[11px] text-zinc-500">
                  Public LinkedIn snippets, directories, and press coverage discovered via web search.
                </p>
              </div>
              <div className="divide-y divide-border/70 rounded-xl border border-border/80 bg-elevated/30">
                {results.external_mentions.map((em, idx) => (
                  <a
                    key={idx}
                    href={em.url}
                    target="_blank"
                    rel="noreferrer"
                    className="block px-4 py-3 hover:bg-elevated/70 transition"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-indigo-300 hover:underline truncate">{em.title}</span>
                      <span className="font-mono text-[10px] text-zinc-500 shrink-0">{em.domain} · {em.provider}</span>
                    </div>
                    {em.snippet && <p className="text-[11px] text-zinc-400 mt-1 line-clamp-2">{em.snippet}</p>}
                  </a>
                ))}
              </div>
            </div>
          )}

          {/* Public / Role-Based Emails Card */}
          {results.role_emails.length > 0 && (
            <div className="rounded-2xl border border-border bg-surface p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
                    <Mail className="h-4 w-4 text-zinc-400" />
                    Generic / Role Addresses ({results.role_emails.length})
                  </h3>
                  <p className="text-[11px] text-zinc-500">
                    Shared company inboxes — flagged as <span className="text-zinc-300">Role</span> and never treated as primary decision-maker contacts.
                  </p>
                </div>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {results.role_emails.map((re) => (
                  <div
                    key={re.id}
                    className="rounded-xl border border-border/80 bg-elevated/40 px-3.5 py-2.5 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs text-zinc-100 truncate">{re.address}</span>
                        <button
                          onClick={() => handleCopy(re.address)}
                          className="text-zinc-500 hover:text-zinc-200 transition"
                          title="Copy email"
                        >
                          {copiedEmail === re.address ? (
                            <Check className="h-3.5 w-3.5 text-emerald-400" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                        </button>
                      </div>
                      <div className="flex items-center gap-2.5 mt-1">
                        <EmailTypeBadge type={re.classification} isRole={true} />
                        <VerificationBadge status={re.verification_status} />
                      </div>
                    </div>
                    {re.source_url && (
                      <a
                        href={re.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-[11px] text-indigo-400 hover:underline inline-flex items-center gap-1 shrink-0"
                      >
                        Source <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function PersonResultRow({
  person,
  copiedEmail,
  onCopy,
  onViewEvidence,
}: {
  person: LookupPerson;
  copiedEmail: string | null;
  onCopy: (email: string) => void;
  onViewEvidence: () => void;
}) {
  const isMatched = Boolean(person.name_match);

  return (
    <div
      className={`px-5 py-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4 transition ${
        isMatched
          ? "bg-indigo-500/[0.07] border-l-2 border-l-indigo-500"
          : "hover:bg-elevated/40"
      }`}
    >
      {/* Person & Title */}
      <div className="flex items-start gap-3 min-w-0 lg:w-[34%]">
        <div
          className={`h-9 w-9 rounded-full flex items-center justify-center text-xs font-semibold shrink-0 border ${
            isMatched
              ? "bg-indigo-600/25 border-indigo-400/50 text-indigo-200"
              : "bg-zinc-800/80 border-zinc-700 text-zinc-300"
          }`}
        >
          {getInitials(person.full_name)}
        </div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-zinc-100">{person.full_name}</span>
            {isMatched && (
              <span className="rounded bg-indigo-500/20 border border-indigo-400/40 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-indigo-200">
                {person.name_match === "exact" ? "Match" : "Partial Match"}
              </span>
            )}
            <PriorityBadge priority={person.outreach_priority} />
          </div>
          <div className="text-xs text-zinc-300 mt-0.5">{person.title}</div>
          <div className="text-[11px] text-zinc-500 mt-0.5">
            {person.department} · {person.seniority.replace("_", " ")}
          </div>
          {person.quality_reason && (
            <div
              className={`text-[10px] mt-1 leading-snug ${
                person.is_high_quality_contact && person.email_type === "discovered"
                  ? "text-emerald-400/90"
                  : person.is_role_address
                  ? "text-amber-400/90"
                  : "text-zinc-500"
              }`}
            >
              {person.quality_reason}
            </div>
          )}
        </div>
      </div>

      {/* Email + Type + Verification + Inline Source */}
      <div className="lg:w-[33%] min-w-0">
        {person.email ? (
          <div className="space-y-1">
            <div className="flex items-center gap-1.5">
              <span className="font-mono text-xs text-zinc-100 truncate">{person.email}</span>
              <button
                onClick={() => onCopy(person.email!)}
                className="text-zinc-500 hover:text-zinc-200 transition shrink-0"
                title="Copy email"
              >
                {copiedEmail === person.email ? (
                  <Check className="h-3.5 w-3.5 text-emerald-400" />
                ) : (
                  <Copy className="h-3.5 w-3.5" />
                )}
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <EmailTypeBadge type={person.email_type} isRole={person.is_role_address} />
              <VerificationBadge status={person.verification_status} />
              {person.email_type === "inferred" && person.pattern_used && (
                <span className="text-[10px] font-mono text-amber-300/80">
                  {person.pattern_used} ({Math.round(person.contact_confidence_score)}%)
                </span>
              )}
            </div>
            {person.verification_detail && (
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10px] font-mono text-zinc-500">
                <span className="text-zinc-400">
                  {person.verification_detail.verification_source === "pingutil"
                    ? "via Pingutil"
                    : person.verification_detail.verification_source === "local_smtp+pingutil"
                    ? "via SMTP+Pingutil"
                    : person.verification_detail.verification_source === "local_smtp"
                    ? "via SMTP"
                    : "via DNS/MX"}
                </span>
                <span>{person.verification_detail.mx_ok ? `MX: ${person.verification_detail.mail_provider || "OK"}` : "No MX"}</span>
                {person.verification_detail.pingutil?.ok && person.verification_detail.pingutil.score !== undefined && person.verification_detail.pingutil.score !== null ? (
                  <span className="text-indigo-300">
                    Pingutil: {person.verification_detail.pingutil.score}/100{person.verification_detail.pingutil.reason ? ` (${person.verification_detail.pingutil.reason})` : ""}
                  </span>
                ) : (
                  <span>SMTP: {person.verification_detail.smtp_status}</span>
                )}
                {person.verification_detail.catch_all_status !== "not_checked" && (
                  <span>Catch-all: {person.verification_detail.catch_all_status}</span>
                )}
                {person.verification_detail.has_spf && <span className="text-emerald-500/80">SPF</span>}
                {person.verification_detail.has_dmarc && <span className="text-emerald-500/80">DMARC</span>}
              </div>
            )}
            {person.source_urls?.[0] && (
              <a
                href={person.source_urls[0]}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[10px] text-indigo-400/90 hover:text-indigo-300 hover:underline truncate max-w-full"
              >
                <ExternalLink className="h-2.5 w-2.5 shrink-0" />
                <span className="truncate">{person.source_urls[0].replace(/^https?:\/\/(www\.)?/, "")}</span>
              </a>
            )}
          </div>
        ) : (
          <div className="space-y-1">
            <div className="text-xs text-zinc-500 italic">No personal email exposed</div>
            <div className="flex items-center gap-2">
              <EmailTypeBadge type="unknown" />
              {person.source_urls?.[0] && (
                <a
                  href={person.source_urls[0]}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[10px] text-indigo-400/90 hover:underline truncate max-w-[180px]"
                >
                  <ExternalLink className="h-2.5 w-2.5 shrink-0" /> Source
                </a>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Scores + Evidence CTA */}
      <div className="flex items-center justify-between lg:justify-end gap-5 lg:w-[33%]">
        <div className="flex items-center gap-4 text-center">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-zinc-500">Auth</div>
            <div className={`font-mono text-xs font-semibold ${scoreColor(person.authority_score)}`}>
              {Math.round(person.authority_score)}
            </div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wider text-zinc-500">Rel</div>
            <div className={`font-mono text-xs font-semibold ${scoreColor(person.service_relevance_score)}`}>
              {Math.round(person.service_relevance_score)}
            </div>
          </div>
          <div className="pl-2 border-l border-border">
            <div className="text-[10px] uppercase tracking-wider text-zinc-500">Score</div>
            <div className={`font-mono text-sm font-bold ${scoreColor(person.overall_score)}`}>
              {person.overall_score.toFixed(1)}
            </div>
          </div>
        </div>

        <button
          onClick={onViewEvidence}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-elevated hover:border-indigo-500/60 hover:bg-indigo-600/15 hover:text-indigo-200 px-3 py-2 text-xs font-medium text-zinc-200 transition shrink-0"
        >
          <FileSearch className="h-3.5 w-3.5" />
          View Evidence
        </button>
      </div>
    </div>
  );
}
