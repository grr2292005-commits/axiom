"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Building2,
  Download,
  ExternalLink,
  Layers,
  LayoutDashboard,
  RefreshCw,
  Search,
  Upload,
  Users,
  CheckCircle2,
  AlertTriangle,
  Cpu,
} from "lucide-react";
import { API_BASE, apiFetch, formatShortDate, scoreColor } from "@/lib/api";
import type {
  Campaign,
  CompanyItem,
  CrawlJobItem,
  DecisionMaker,
  OverviewResponse,
  SystemStatus,
} from "@/lib/types";
import {
  EmailTypeBadge,
  MiniScore,
  PriorityBadge,
  StatusBadge,
  VerificationBadge,
} from "./badges";
import { EvidenceDrawer } from "./EvidenceDrawer";
import { CompanyDrawer } from "./CompanyDrawer";
import { ImportModal } from "./ImportModal";
import { CampaignsPanel } from "./CampaignsPanel";
import { SearchLookupView } from "./SearchLookupView";

type Tab = "search" | "overview" | "people" | "companies" | "jobs" | "campaigns";

export function DashboardApp() {
  const [tab, setTab] = useState<Tab>("search");
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [activeCampaignId, setActiveCampaignId] = useState<number | undefined>();
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [people, setPeople] = useState<DecisionMaker[]>([]);
  const [companies, setCompanies] = useState<CompanyItem[]>([]);
  const [jobs, setJobs] = useState<CrawlJobItem[]>([]);
  const [system, setSystem] = useState<SystemStatus | null>(null);

  // Filters
  const [search, setSearch] = useState("");
  const [emailTypeFilter, setEmailTypeFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [companySearch, setCompanySearch] = useState("");

  // Drawers / Modals
  const [importOpen, setImportOpen] = useState(false);
  const [selectedPersonId, setSelectedPersonId] = useState<number | null>(null);
  const [selectedCompanyId, setSelectedCompanyId] = useState<number | null>(null);
  const [apiError, setApiError] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  const loadAll = useCallback(async (campId?: number) => {
    setRefreshing(true);
    try {
      const camps = await apiFetch<Campaign[]>("/api/campaigns");
      setCampaigns(camps);
      const effectiveCampId =
        campId ?? activeCampaignId ?? camps.find((c) => c.is_default)?.id ?? camps[0]?.id;
      if (effectiveCampId && effectiveCampId !== activeCampaignId) {
        setActiveCampaignId(effectiveCampId);
      }

      const cq = effectiveCampId ? `?campaign_id=${effectiveCampId}` : "";
      const dmParams = new URLSearchParams();
      if (effectiveCampId) dmParams.set("campaign_id", String(effectiveCampId));
      if (search.trim()) dmParams.set("search", search.trim());
      if (emailTypeFilter) dmParams.set("email_type", emailTypeFilter);
      if (priorityFilter) dmParams.set("priority", priorityFilter);

      const compParams = new URLSearchParams();
      if (effectiveCampId) compParams.set("campaign_id", String(effectiveCampId));
      if (companySearch.trim()) compParams.set("search", companySearch.trim());

      const [ov, dm, co, jb, sys] = await Promise.all([
        apiFetch<OverviewResponse>(`/api/overview${cq}`),
        apiFetch<{ items: DecisionMaker[] }>(`/api/decision-makers?${dmParams.toString()}`),
        apiFetch<{ items: CompanyItem[] }>(`/api/companies?${compParams.toString()}`),
        apiFetch<{ items: CrawlJobItem[] }>("/api/jobs?limit=80"),
        apiFetch<SystemStatus>("/api/system/status"),
      ]);

      setOverview(ov);
      setPeople(dm.items);
      setCompanies(co.items);
      setJobs(jb.items);
      setSystem(sys);
      setApiError("");
    } catch (e) {
      setApiError(
        e instanceof Error
          ? `Cannot reach backend API (${API_BASE}): ${e.message}`
          : "Cannot reach backend API"
      );
    } finally {
      setRefreshing(false);
    }
  }, [activeCampaignId, search, emailTypeFilter, priorityFilter, companySearch]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  // Auto-poll while jobs are queued or running
  useEffect(() => {
    const hasActive = jobs.some((j) => j.status === "queued" || j.status === "running");
    if (!hasActive) return;
    const t = setInterval(() => loadAll(activeCampaignId), 3000);
    return () => clearInterval(t);
  }, [jobs, activeCampaignId, loadAll]);

  async function retryJob(jobId: number) {
    await apiFetch(`/api/jobs/${jobId}/retry`, { method: "POST" });
    loadAll(activeCampaignId);
  }

  const navItems: Array<{ id: Tab; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: "search", label: "Search", icon: <Search className="h-4 w-4" /> },
    { id: "overview", label: "Overview", icon: <LayoutDashboard className="h-4 w-4" /> },
    { id: "people", label: "Decision-Makers", icon: <Users className="h-4 w-4" />, badge: people.length || undefined },
    { id: "companies", label: "Companies", icon: <Building2 className="h-4 w-4" />, badge: companies.length || undefined },
    {
      id: "jobs",
      label: "Jobs & Health",
      icon: <Activity className="h-4 w-4" />,
      badge: overview?.metrics.active_jobs || undefined,
    },
    { id: "campaigns", label: "Campaigns & Export", icon: <Layers className="h-4 w-4" /> },
  ];

  const m = overview?.metrics;

  return (
    <div className="min-h-screen flex bg-canvas text-zinc-100">
      {/* Sidebar */}
      <aside className="w-60 shrink-0 border-r border-border bg-surface/60 flex flex-col">
        <div className="px-4 py-5 border-b border-border">
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-lg bg-zinc-900 border border-indigo-500/40 flex items-center justify-center shadow-[0_0_20px_rgba(99,102,241,0.18)]">
              <svg viewBox="0 0 24 24" className="h-4.5 w-4.5 h-5 w-5" fill="none" aria-hidden="true">
                <path d="M12 3L4 20H8.2L12 11.2L15.8 20H20L12 3Z" fill="#e4e4e7" />
                <path d="M9.4 15.6H14.6" stroke="#818cf8" strokeWidth="2.2" strokeLinecap="round" />
              </svg>
            </div>
            <div>
              <div className="text-[15px] font-semibold tracking-tight leading-tight text-zinc-50">Axiom</div>
              <div className="text-[10px] font-mono text-zinc-500 tracking-wide">EVIDENCE-BACKED INTEL</div>
            </div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1">
          {navItems.map((item, idx) => {
            const active = tab === item.id;
            return (
              <div key={item.id}>
                {idx === 1 && (
                  <div className="pt-3 pb-1 px-3 text-[10px] font-mono uppercase tracking-wider text-zinc-600">
                    Workspace & Bulk
                  </div>
                )}
                <button
                  onClick={() => setTab(item.id)}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-md text-xs font-medium transition ${
                    active
                      ? "bg-indigo-600/15 text-indigo-300 border border-indigo-500/30"
                      : "text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900 border border-transparent"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    {item.icon}
                    {item.label}
                  </span>
                  {item.badge !== undefined && (
                    <span className="font-mono text-[10px] rounded bg-zinc-800 px-1.5 py-0.5 text-zinc-300">
                      {item.badge}
                    </span>
                  )}
                </button>
              </div>
            );
          })}
        </nav>

        {/* System Status Footer */}
        <div className="p-3 border-t border-border space-y-2 text-[11px]">
          <div className="font-mono uppercase tracking-wider text-[10px] text-zinc-500 px-1">Runtime</div>
          <div className="rounded-lg border border-border bg-canvas/70 p-2.5 space-y-1.5">
            <StatusDot label="Crawler" value={system?.firecrawl_reachable ? "Firecrawl" : "HTTP robots"} ok={true} />
            <StatusDot
              label="Search"
              value={
                system?.extras?.searxng_state === "fallback_serper"
                  ? "Serper fallback"
                  : system?.extras?.searxng_state === "rate_limited"
                  ? "Throttled"
                  : system?.searxng_reachable
                  ? "SearXNG"
                  : system?.serper_configured
                  ? "Serper"
                  : "Offline"
              }
              ok={Boolean(
                system?.extras?.searxng_state === "fallback_serper" ||
                  (system?.searxng_reachable && system?.extras?.searxng_state !== "rate_limited") ||
                  system?.serper_configured
              )}
            />
            <StatusDot
              label="LLM"
              value={
                system?.extras?.llm_state === "loaded"
                  ? "Loaded (8090)"
                  : system?.extras?.llm_state === "loading"
                  ? "Loading..."
                  : system?.extras?.llm_state === "idle_unloaded"
                  ? "On-demand"
                  : system?.openrouter_configured
                  ? "OpenRouter"
                  : "Heuristic"
              }
              ok={Boolean(system?.llm_local_reachable || system?.extras?.llm_state === "idle_unloaded" || system?.openrouter_configured)}
            />
            <StatusDot label="SMTP Probe" value={system?.smtp_probe_enabled ? "Active" : "MX only"} ok={true} />
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col">
        {/* Top Bar */}
        <header className="h-14 border-b border-border bg-surface/40 backdrop-blur px-6 flex items-center justify-between gap-4 sticky top-0 z-20">
          <div className="flex items-center gap-3 min-w-0">
            <span className="text-xs text-zinc-500">Campaign:</span>
            <select
              value={activeCampaignId || ""}
              onChange={(e) => setActiveCampaignId(Number(e.target.value))}
              className="rounded-md border border-border bg-canvas px-2.5 py-1.5 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none max-w-[260px]"
            >
              {campaigns.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => loadAll(activeCampaignId)}
              className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-900"
              title="Refresh"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            </button>
            <a
              href={`${API_BASE}/api/exports/decision-makers.csv${activeCampaignId ? `?campaign_id=${activeCampaignId}` : ""}`}
              className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900"
            >
              <Download className="h-3.5 w-3.5" /> Export CSV
            </a>
            <button
              onClick={() => setImportOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-md border border-border bg-elevated/70 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
            >
              <Upload className="h-3.5 w-3.5" /> Bulk CSV Import
            </button>
          </div>
        </header>

        <main className="flex-1 p-6 max-w-[1440px] w-full mx-auto space-y-6">
          {apiError && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{apiError}</span>
            </div>
          )}

          {/* PRIMARY HUNTER-STYLE SEARCH TAB */}
          {tab === "search" && (
            <SearchLookupView
              activeCampaignId={activeCampaignId}
              recentDomains={companies.map((c) => c.canonical_domain)}
              firecrawlAvailable={Boolean(system?.firecrawl_reachable)}
              searchAvailable={Boolean(system?.searxng_reachable || system?.serper_configured)}
              onSelectPerson={setSelectedPersonId}
              onSelectCompany={setSelectedCompanyId}
              onDataUpdated={() => loadAll(activeCampaignId)}
            />
          )}

          {/* OVERVIEW TAB */}
          {tab === "overview" && (
            <div className="space-y-6">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <h1 className="text-xl font-semibold tracking-tight text-zinc-100">
                    Intelligence Overview
                  </h1>
                  <p className="text-xs text-zinc-400 mt-1">
                    Ranked decision-makers backed by source URLs, timestamps, and honest contact labels.
                  </p>
                </div>
                {overview?.metrics.active_jobs ? (
                  <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/40 bg-indigo-500/10 px-3 py-1 text-xs text-indigo-300">
                    <RefreshCw className="h-3 w-3 animate-spin" />
                    Processing {overview.metrics.active_jobs} domain job(s)...
                  </div>
                ) : null}
              </div>

              {/* KPI Cards */}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <KpiCard
                  label="Companies Researched"
                  value={m?.complete_companies ?? 0}
                  sub={`${m?.total_companies ?? 0} total tracked`}
                />
                <KpiCard
                  label="Decision-Makers"
                  value={m?.total_people ?? 0}
                  sub={`${m?.critical_leads ?? 0} critical · ${m?.high_leads ?? 0} high`}
                />
                <KpiCard
                  label="Discovered Emails"
                  value={m?.discovered_emails ?? 0}
                  sub={`${m?.personal_discovered_emails ?? 0} personal · ${m?.role_discovered_emails ?? 0} role`}
                  accent="emerald"
                />
                <KpiCard
                  label="Inferred Candidates"
                  value={m?.inferred_emails ?? 0}
                  sub={`Pattern-based · ${m?.evidence_coverage_pct ?? 0}% claim provenance`}
                  accent="amber"
                />
              </div>

              {/* Top Ranked Preview */}
              <div className="rounded-xl border border-border bg-surface overflow-hidden">
                <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">Top Ranked Decision-Makers</h2>
                    <p className="text-[11px] text-zinc-400">
                      Scored for <span className="text-zinc-200">{overview?.active_campaign?.name || "active campaign"}</span>
                    </p>
                  </div>
                  <button
                    onClick={() => setTab("people")}
                    className="text-xs text-indigo-400 hover:underline"
                  >
                    View all ({people.length}) →
                  </button>
                </div>

                {people.length === 0 ? (
                  <div className="p-10 text-center space-y-3">
                    <div className="text-sm text-zinc-300">No companies researched yet.</div>
                    <p className="text-xs text-zinc-500 max-w-md mx-auto">
                      Import a CSV or paste a few real company domains (e.g. <span className="font-mono">posthog.com</span>, <span className="font-mono">cal.com</span>, <span className="font-mono">linear.app</span>) to crawl team pages, extract decision-makers, verify MX records, and rank leads with full evidence.
                    </p>
                    <button
                      onClick={() => setImportOpen(true)}
                      className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500"
                    >
                      <Upload className="h-3.5 w-3.5" /> Import First Batch
                    </button>
                  </div>
                ) : (
                  <DecisionMakerTable rows={people.slice(0, 8)} onSelectPerson={setSelectedPersonId} onSelectCompany={setSelectedCompanyId} />
                )}
              </div>

              {/* Recent Batches */}
              {overview && overview.recent_batches.length > 0 && (
                <div className="rounded-xl border border-border bg-surface p-4">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-3">Recent Import Batches</h3>
                  <div className="divide-y divide-border/70">
                    {overview.recent_batches.map((b) => (
                      <div key={b.id} className="py-2.5 flex items-center justify-between gap-3 text-xs">
                        <div>
                          <span className="font-medium text-zinc-100">{b.name}</span>
                          <span className="text-zinc-500 ml-2 font-mono text-[11px]">{b.source_filename}</span>
                        </div>
                        <div className="flex items-center gap-3">
                          <span className="font-mono text-zinc-400">
                            {b.completed_domains}/{b.total_domains} done
                            {b.failed_domains > 0 ? ` · ${b.failed_domains} failed` : ""}
                          </span>
                          <StatusBadge status={b.status} />
                          <span className="font-mono text-[11px] text-zinc-500">{formatShortDate(b.created_at)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* DECISION-MAKERS TAB */}
          {tab === "people" && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h1 className="text-lg font-semibold text-zinc-100">Decision-Makers</h1>
                  <p className="text-xs text-zinc-400">
                    Click any row to inspect claim provenance, source URLs, timestamps, and DNS/MX verification checks.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <Search className="h-3.5 w-3.5 text-zinc-500 absolute left-2.5 top-2.5" />
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Search name, role, domain..."
                      className="rounded-md border border-border bg-surface pl-8 pr-3 py-1.5 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none w-56"
                    />
                  </div>
                  <select
                    value={emailTypeFilter}
                    onChange={(e) => setEmailTypeFilter(e.target.value)}
                    className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="">All email types</option>
                    <option value="discovered">Discovered</option>
                    <option value="inferred">Inferred</option>
                    <option value="unknown">Unknown</option>
                    <option value="suppressed">Suppressed</option>
                  </select>
                  <select
                    value={priorityFilter}
                    onChange={(e) => setPriorityFilter(e.target.value)}
                    className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="">All priorities</option>
                    <option value="critical">Critical</option>
                    <option value="high">High</option>
                    <option value="medium">Medium</option>
                    <option value="low">Low</option>
                  </select>
                </div>
              </div>

              <div className="rounded-xl border border-border bg-surface overflow-hidden">
                <DecisionMakerTable rows={people} onSelectPerson={setSelectedPersonId} onSelectCompany={setSelectedCompanyId} />
              </div>
            </div>
          )}

          {/* COMPANIES TAB */}
          {tab === "companies" && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h1 className="text-lg font-semibold text-zinc-100">Companies</h1>
                  <p className="text-xs text-zinc-400">Canonicalized domains, industry, tech signals, learned email patterns, and source counts.</p>
                </div>
                <div className="flex items-center gap-2">
                  <div className="relative">
                    <Search className="h-3.5 w-3.5 text-zinc-500 absolute left-2.5 top-2.5" />
                    <input
                      value={companySearch}
                      onChange={(e) => setCompanySearch(e.target.value)}
                      placeholder="Filter companies..."
                      className="rounded-md border border-border bg-surface pl-8 pr-3 py-1.5 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none w-52"
                    />
                  </div>
                  <a
                    href={`${API_BASE}/api/exports/companies.csv${activeCampaignId ? `?campaign_id=${activeCampaignId}` : ""}`}
                    className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900"
                  >
                    <Download className="h-3.5 w-3.5" /> Companies CSV
                  </a>
                </div>
              </div>

              <div className="rounded-xl border border-border bg-surface overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-elevated/60 text-[11px] uppercase tracking-wider text-zinc-500 border-b border-border">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">Company</th>
                      <th className="px-4 py-2.5 font-medium">Industry / Model</th>
                      <th className="px-4 py-2.5 font-medium">Fit</th>
                      <th className="px-4 py-2.5 font-medium">People</th>
                      <th className="px-4 py-2.5 font-medium">Emails (D / I)</th>
                      <th className="px-4 py-2.5 font-medium">Pattern</th>
                      <th className="px-4 py-2.5 font-medium">Signals</th>
                      <th className="px-4 py-2.5 font-medium">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/70">
                    {companies.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="px-4 py-8 text-center text-zinc-500">
                          No companies yet. Import domains to start researching.
                        </td>
                      </tr>
                    ) : (
                      companies.map((c) => (
                        <tr
                          key={c.id}
                          onClick={() => setSelectedCompanyId(c.id)}
                          className="hover:bg-elevated/50 cursor-pointer transition"
                        >
                          <td className="px-4 py-3">
                            <div className="font-medium text-zinc-100">{c.name}</div>
                            <div className="font-mono text-[11px] text-zinc-500">{c.canonical_domain}</div>
                          </td>
                          <td className="px-4 py-3 text-zinc-300">
                            <div>{c.industry}</div>
                            <div className="text-[11px] text-zinc-500">{c.business_model}</div>
                          </td>
                          <td className="px-4 py-3 font-mono font-medium">
                            {c.company_fit_score !== null ? (
                              <span className={scoreColor(c.company_fit_score)}>{Math.round(c.company_fit_score)}</span>
                            ) : (
                              <span className="text-zinc-600">—</span>
                            )}
                          </td>
                          <td className="px-4 py-3 font-mono text-zinc-200">{c.people_count}</td>
                          <td className="px-4 py-3 font-mono">
                            <span className="text-emerald-400">{c.discovered_emails}</span>
                            <span className="text-zinc-600"> / </span>
                            <span className="text-amber-400">{c.inferred_emails}</span>
                          </td>
                          <td className="px-4 py-3 font-mono text-[11px] text-zinc-400">
                            {c.learned_pattern || "—"}
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex flex-wrap gap-1 max-w-[200px]">
                              {c.tech_signals.slice(0, 3).map((t) => (
                                <span key={t} className="rounded border border-zinc-800 bg-canvas px-1.5 py-0.5 text-[10px] font-mono text-zinc-400">
                                  {t}
                                </span>
                              ))}
                              {c.tech_signals.length > 3 && (
                                <span className="text-[10px] text-zinc-500">+{c.tech_signals.length - 3}</span>
                              )}
                            </div>
                          </td>
                          <td className="px-4 py-3">
                            <StatusBadge status={c.research_status} />
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* JOBS & HEALTH TAB */}
          {tab === "jobs" && (
            <div className="space-y-6">
              {system && (
                <div className="rounded-xl border border-border bg-surface p-5 space-y-3">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
                      <Cpu className="h-4 w-4 text-indigo-400" /> System Diagnostics & Clean Port Map
                    </div>
                    {system.extras?.llm_state === "loaded" && (
                      <button
                        onClick={async () => {
                          await apiFetch("/api/system/llm/unload", { method: "POST" });
                          loadAll(activeCampaignId);
                        }}
                        className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/20"
                      >
                        Unload LLM (Free VRAM)
                      </button>
                    )}
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-xs">
                    <DiagPill label="Database" value={system.database} />
                    <DiagPill label="Crawler (3002)" value={system.crawler_default} />
                    <DiagPill
                      label="Search (8080)"
                      value={
                        system.extras?.searxng_state === "fallback_serper"
                          ? `Serper fallback (${String(system.extras?.search_cached_queries ?? 0)} cached)`
                          : system.extras?.searxng_state === "rate_limited"
                          ? `SearXNG throttled (${String(system.extras?.search_cached_queries ?? 0)} cached)`
                          : system.searxng_reachable
                          ? `SearXNG live (${String(system.extras?.search_cached_queries ?? 0)} cached)`
                          : "Offline"
                      }
                    />
                    <DiagPill
                      label="Pingutil Verifier"
                      value={
                        system.extras?.pingutil_configured
                          ? system.extras?.pingutil_always_use
                            ? "Always on"
                            : "Smart fallback"
                          : "Optional (no key)"
                      }
                    />
                    <DiagPill
                      label="Local LLM (8090)"
                      value={
                        system.extras?.llm_state === "loaded"
                          ? `Loaded (${system.extras?.llm_seconds_until_unload ?? "?"}s idle left)`
                          : system.extras?.llm_state === "idle_unloaded"
                          ? "Idle unloaded (auto-loads)"
                          : "Heuristic fallback"
                      }
                    />
                  </div>
                  {Boolean(system.extras?.pingutil_configured) && (
                    <label className="inline-flex items-center gap-2 text-xs text-zinc-300 cursor-pointer pt-1">
                      <input
                        type="checkbox"
                        checked={Boolean(system.extras?.pingutil_always_use)}
                        onChange={async (e) => {
                          await apiFetch("/api/system/settings", {
                            method: "PATCH",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ pingutil_always_use: e.target.checked }),
                          });
                          loadAll(activeCampaignId);
                        }}
                        className="rounded border-zinc-700 bg-canvas accent-indigo-500"
                      />
                      Always run Pingutil even when local SMTP succeeds
                    </label>
                  )}
                  {system.notes.length > 0 && (
                    <ul className="space-y-1 text-xs text-zinc-400 list-disc list-inside pt-1">
                      {system.notes.map((n, i) => (
                        <li key={i}>{n}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              <div className="rounded-xl border border-border bg-surface overflow-x-auto">
                <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-zinc-100">Crawl & Research Jobs ({jobs.length})</h2>
                </div>
                <table className="w-full text-left text-xs">
                  <thead className="bg-elevated/60 text-[11px] uppercase tracking-wider text-zinc-500 border-b border-border">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">Domain</th>
                      <th className="px-4 py-2.5 font-medium">Status / Stage</th>
                      <th className="px-4 py-2.5 font-medium">Provider</th>
                      <th className="px-4 py-2.5 font-medium">Pages</th>
                      <th className="px-4 py-2.5 font-medium">People</th>
                      <th className="px-4 py-2.5 font-medium">Emails (D/I)</th>
                      <th className="px-4 py-2.5 font-medium">Time</th>
                      <th className="px-4 py-2.5 font-medium">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/70">
                    {jobs.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="px-4 py-8 text-center text-zinc-500">
                          No jobs queued yet.
                        </td>
                      </tr>
                    ) : (
                      jobs.map((j) => (
                        <tr key={j.id} className="hover:bg-elevated/40">
                          <td className="px-4 py-3 font-mono text-zinc-200">{j.input_domain}</td>
                          <td className="px-4 py-3">
                            <div className="flex items-center gap-2">
                              <StatusBadge status={j.status} />
                              <span className="text-[11px] text-zinc-500 font-mono">{j.stage}</span>
                            </div>
                            {j.error_message && (
                              <div className="text-[11px] text-rose-400 mt-1 max-w-md truncate">{j.error_message}</div>
                            )}
                          </td>
                          <td className="px-4 py-3 font-mono text-zinc-400">{j.provider}</td>
                          <td className="px-4 py-3 font-mono text-zinc-300">{j.pages_crawled}</td>
                          <td className="px-4 py-3 font-mono text-zinc-300">{j.people_found}</td>
                          <td className="px-4 py-3 font-mono">
                            <span className="text-emerald-400">{j.emails_discovered}</span>
                            <span className="text-zinc-600">/</span>
                            <span className="text-amber-400">{j.emails_inferred}</span>
                          </td>
                          <td className="px-4 py-3 font-mono text-zinc-400">
                            {j.duration_ms ? `${(j.duration_ms / 1000).toFixed(1)}s` : "—"}
                          </td>
                          <td className="px-4 py-3">
                            {j.status === "failed" && (
                              <button
                                onClick={() => retryJob(j.id)}
                                className="rounded border border-border px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800"
                              >
                                Retry
                              </button>
                            )}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* CAMPAIGNS & EXPORT TAB */}
          {tab === "campaigns" && (
            <CampaignsPanel
              campaigns={campaigns}
              activeCampaignId={activeCampaignId}
              onSelectCampaign={(id) => {
                setActiveCampaignId(id);
                setTab("people");
              }}
              onRefresh={() => loadAll(activeCampaignId)}
            />
          )}
        </main>
      </div>

      <ImportModal
        open={importOpen}
        campaigns={campaigns}
        activeCampaignId={activeCampaignId}
        onClose={() => setImportOpen(false)}
        onSubmitted={() => {
          setTab("jobs");
          loadAll(activeCampaignId);
        }}
      />

      <EvidenceDrawer
        personId={selectedPersonId}
        campaignId={activeCampaignId}
        onClose={() => setSelectedPersonId(null)}
        onChanged={() => loadAll(activeCampaignId)}
      />

      <CompanyDrawer
        companyId={selectedCompanyId}
        onClose={() => setSelectedCompanyId(null)}
        onSelectPerson={(pid) => {
          setSelectedCompanyId(null);
          setSelectedPersonId(pid);
        }}
      />
    </div>
  );
}

function DecisionMakerTable({
  rows,
  onSelectPerson,
  onSelectCompany,
}: {
  rows: DecisionMaker[];
  onSelectPerson: (id: number) => void;
  onSelectCompany: (id: number) => void;
}) {
  if (rows.length === 0) {
    return (
      <div className="px-4 py-10 text-center text-xs text-zinc-500">
        No decision-makers match your current filters.
      </div>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead className="bg-elevated/60 text-[11px] uppercase tracking-wider text-zinc-500 border-b border-border">
          <tr>
            <th className="px-4 py-2.5 font-medium">Person & Role</th>
            <th className="px-4 py-2.5 font-medium">Company</th>
            <th className="px-4 py-2.5 font-medium">Email & Type</th>
            <th className="px-4 py-2.5 font-medium">Verification</th>
            <th className="px-4 py-2.5 font-medium">Separate Scores (A / R / F / E / C)</th>
            <th className="px-4 py-2.5 font-medium text-right">Overall</th>
            <th className="px-4 py-2.5 font-medium">Evidence</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/70">
          {rows.map((r) => (
            <tr
              key={`${r.person_id}-${r.company_id}`}
              onClick={() => onSelectPerson(r.person_id)}
              className="hover:bg-elevated/50 cursor-pointer transition"
            >
              <td className="px-4 py-3">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-zinc-100">{r.full_name}</span>
                  <PriorityBadge priority={r.outreach_priority} />
                </div>
                <div className="text-[11px] text-zinc-400 mt-0.5 max-w-[230px] truncate">{r.title}</div>
              </td>
              <td
                className="px-4 py-3"
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectCompany(r.company_id);
                }}
              >
                <div className="text-zinc-200 hover:text-indigo-300">{r.company_name}</div>
                <div className="font-mono text-[11px] text-zinc-500">{r.canonical_domain}</div>
              </td>
              <td className="px-4 py-3">
                <div className="font-mono text-[11px] text-zinc-200 mb-1">
                  {r.email || <span className="text-zinc-500 font-sans italic">No address found</span>}
                </div>
                <EmailTypeBadge type={r.email_type} isRole={r.is_role_address} />
              </td>
              <td className="px-4 py-3">
                <VerificationBadge status={r.verification_status} />
              </td>
              <td className="px-4 py-3">
                <div className="flex items-center gap-2">
                  <MiniScore label="A" value={r.authority_score} />
                  <MiniScore label="R" value={r.service_relevance_score} />
                  <MiniScore label="F" value={r.company_fit_score} />
                  <MiniScore label="E" value={r.evidence_score} />
                  <MiniScore label="C" value={r.contact_confidence_score} />
                </div>
              </td>
              <td className="px-4 py-3 text-right">
                <span className={`font-mono text-sm font-semibold ${scoreColor(r.overall_score)}`}>
                  {r.overall_score.toFixed(1)}
                </span>
              </td>
              <td className="px-4 py-3" onClick={(e) => e.stopPropagation()}>
                {r.source_urls[0] ? (
                  <a
                    href={r.source_urls[0]}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] text-indigo-400 hover:underline"
                  >
                    Source <ExternalLink className="h-3 w-3" />
                  </a>
                ) : (
                  <span className="text-[11px] text-zinc-600">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  accent,
}: {
  label: string;
  value: number;
  sub: string;
  accent?: "emerald" | "amber";
}) {
  const numColor =
    accent === "emerald" ? "text-emerald-400" : accent === "amber" ? "text-amber-400" : "text-zinc-100";
  return (
    <div className="rounded-xl border border-border bg-surface p-4">
      <div className="text-[11px] uppercase tracking-wider text-zinc-500">{label}</div>
      <div className={`font-mono text-2xl font-semibold mt-1 ${numColor}`}>{value}</div>
      <div className="text-[11px] text-zinc-400 mt-1">{sub}</div>
    </div>
  );
}

function StatusDot({ label, value, ok }: { label: string; value: string; ok: boolean }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-zinc-500">{label}</span>
      <span className="inline-flex items-center gap-1.5 font-mono text-[10px] text-zinc-300">
        {ok ? (
          <CheckCircle2 className="h-3 w-3 text-emerald-400" />
        ) : (
          <span className="h-1.5 w-1.5 rounded-full bg-zinc-600" />
        )}
        {value}
      </span>
    </div>
  );
}

function DiagPill({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border bg-canvas px-3 py-2">
      <div className="text-[10px] uppercase tracking-wider text-zinc-500">{label}</div>
      <div className="font-mono text-xs text-zinc-200 mt-0.5">{value}</div>
    </div>
  );
}
