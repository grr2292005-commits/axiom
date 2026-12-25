"use client";

import { useEffect, useState } from "react";
import { X, ExternalLink, Globe, Cpu } from "lucide-react";
import { apiFetch, formatShortDate } from "@/lib/api";
import type { CompanyDetail } from "@/lib/types";
import { EmailTypeBadge, StatusBadge, VerificationBadge } from "./badges";

export function CompanyDrawer({
  companyId,
  onClose,
  onSelectPerson,
}: {
  companyId: number | null;
  onClose: () => void;
  onSelectPerson: (personId: number) => void;
}) {
  const [data, setData] = useState<CompanyDetail | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!companyId) {
      setData(null);
      return;
    }
    setLoading(true);
    apiFetch<CompanyDetail>(`/api/companies/${companyId}`)
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }, [companyId]);

  if (!companyId) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-[2px]" onClick={onClose}>
      <div
        className="w-full max-w-2xl bg-surface border-l border-border h-full overflow-y-auto p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between border-b border-border pb-4 mb-5">
          <div>
            <div className="text-xs font-mono uppercase tracking-wider text-zinc-500">Company Intelligence</div>
            <h2 className="text-xl font-semibold text-zinc-100 mt-0.5">{data?.company.name || "Loading..."}</h2>
            {data && (
              <div className="flex items-center gap-2 mt-1">
                <a
                  href={data.company.website_url || `https://${data.company.canonical_domain}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 font-mono text-xs text-indigo-400 hover:underline"
                >
                  <Globe className="h-3 w-3" /> {data.company.canonical_domain}
                </a>
                <StatusBadge status={data.company.research_status} />
              </div>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-md p-1.5 text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {loading && <div className="text-sm text-zinc-400 py-8">Loading company record...</div>}

        {data && !loading && (
          <div className="space-y-6">
            <section className="rounded-lg border border-border bg-elevated/50 p-4 space-y-2">
              <p className="text-sm text-zinc-200 leading-relaxed">{data.company.summary || "No summary available."}</p>
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-400 pt-1">
                <span>Industry: <strong className="text-zinc-200">{data.company.industry}</strong></span>
                <span>Model: <strong className="text-zinc-200">{data.company.business_model}</strong></span>
                {data.company.location && <span>Location: <strong className="text-zinc-200">{data.company.location}</strong></span>}
              </div>
              {data.company.tech_signals.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 pt-2">
                  <Cpu className="h-3 w-3 text-zinc-500 mr-1" />
                  {data.company.tech_signals.map((t) => (
                    <span key={t} className="rounded border border-zinc-700 bg-zinc-800/70 px-1.5 py-0.5 text-[10px] font-mono text-zinc-300">
                      {t}
                    </span>
                  ))}
                </div>
              )}
            </section>

            {/* Learned Email Patterns */}
            {data.patterns.length > 0 && (
              <section>
                <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2">
                  Learned Email Patterns
                </h3>
                <div className="space-y-2">
                  {data.patterns.map((pat, i) => (
                    <div key={i} className="rounded-lg border border-border bg-elevated/30 p-3 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-sm text-zinc-100">{pat.pattern}@{pat.domain}</span>
                        <span className="font-mono text-zinc-400">
                          {pat.support_count}/{pat.total_samples} ({Math.round(pat.consistency_score * 100)}%)
                        </span>
                      </div>
                      <div className="text-zinc-500 mt-1 font-mono text-[11px]">
                        Samples: {pat.sample_emails.join(", ")}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* People */}
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2">
                Discovered People ({data.people.length})
              </h3>
              {data.people.length === 0 ? (
                <div className="text-xs text-zinc-500 rounded-lg border border-dashed border-border p-3">
                  No people extracted yet (site may render team dynamically with JS or require search enrichment).
                </div>
              ) : (
                <div className="rounded-lg border border-border divide-y divide-border/70">
                  {data.people.map((p) => (
                    <button
                      key={`${p.person_id}-${p.title}`}
                      onClick={() => onSelectPerson(p.person_id)}
                      className="w-full text-left px-3.5 py-2.5 hover:bg-elevated/70 flex items-center justify-between gap-2 transition"
                    >
                      <div>
                        <div className="text-sm font-medium text-zinc-100">{p.full_name}</div>
                        <div className="text-xs text-zinc-400">{p.title} · {p.department}</div>
                      </div>
                      <span className="text-[11px] font-mono text-indigo-400">Evidence →</span>
                    </button>
                  ))}
                </div>
              )}
            </section>

            {/* All Emails */}
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2">
                All Emails ({data.emails.length})
              </h3>
              {data.emails.length === 0 ? (
                <div className="text-xs text-zinc-500">No public email addresses discovered on crawled pages.</div>
              ) : (
                <div className="rounded-lg border border-border divide-y divide-border/70">
                  {data.emails.map((e) => (
                    <div key={e.id} className="px-3.5 py-2.5 flex items-center justify-between gap-2 text-xs">
                      <span className="font-mono text-zinc-200">{e.address}</span>
                      <div className="flex items-center gap-2">
                        <EmailTypeBadge type={e.classification} isRole={e.is_role_address} />
                        <VerificationBadge status={e.verification_status} />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Crawled Sources */}
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2">
                Source Pages & Search Links ({data.sources.length})
              </h3>
              <div className="rounded-lg border border-border divide-y divide-border/70">
                {data.sources.map((s) => (
                  <div key={s.id} className="px-3.5 py-2 text-xs flex items-center justify-between gap-3">
                    <a
                      href={s.url}
                      target="_blank"
                      rel="noreferrer"
                      className="text-indigo-400 hover:underline truncate inline-flex items-center gap-1"
                    >
                      <ExternalLink className="h-3 w-3 shrink-0" />
                      {s.url}
                    </a>
                    <span className="font-mono text-[10px] text-zinc-500 shrink-0">
                      {s.crawl_provider} · {s.http_status || "—"} · {formatShortDate(s.retrieved_at)}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
