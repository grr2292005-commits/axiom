"use client";

import { useEffect, useState } from "react";
import { X, ExternalLink, ShieldCheck, Ban, RefreshCw, FileText } from "lucide-react";
import { apiFetch, formatShortDate, scoreColor } from "@/lib/api";
import type { PersonEvidence } from "@/lib/types";
import { EmailTypeBadge, PriorityBadge, VerificationBadge } from "./badges";

export function EvidenceDrawer({
  personId,
  campaignId,
  onClose,
  onChanged,
}: {
  personId: number | null;
  campaignId?: number;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [data, setData] = useState<PersonEvidence | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");

  async function load() {
    if (!personId) return;
    setLoading(true);
    setError("");
    try {
      const q = campaignId ? `?campaign_id=${campaignId}` : "";
      const res = await apiFetch<PersonEvidence>(`/api/people/${personId}/evidence${q}`);
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load evidence");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (personId) load();
    else setData(null);
  }, [personId, campaignId]);

  if (!personId) return null;

  async function handleVerify(emailId: number) {
    setBusyId(emailId);
    try {
      await apiFetch(`/api/emails/${emailId}/verify`, { method: "POST" });
      await load();
      onChanged();
    } finally {
      setBusyId(null);
    }
  }

  async function handleSuppress(email: string, emailId: number) {
    setBusyId(emailId);
    try {
      await apiFetch("/api/suppressions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, reason: "manual_review_suppression" }),
      });
      await load();
      onChanged();
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-[2px]" onClick={onClose}>
      <div
        className="w-full max-w-2xl bg-surface border-l border-border h-full overflow-y-auto p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between border-b border-border pb-4 mb-5">
          <div>
            <div className="text-xs font-mono uppercase tracking-wider text-zinc-500">Evidence & Provenance</div>
            <h2 className="text-xl font-semibold text-zinc-100 mt-0.5">
              {data?.person.full_name || "Loading..."}
            </h2>
            {data?.company && (
              <p className="text-sm text-zinc-400 mt-0.5">
                {data.company.name} · <span className="font-mono text-zinc-300">{data.company.canonical_domain}</span>
              </p>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-md p-1.5 text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800 transition"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {loading && <div className="text-sm text-zinc-400 py-8">Loading provenance records...</div>}
        {error && <div className="text-sm text-rose-400 py-4">{error}</div>}

        {data && !loading && (
          <div className="space-y-6">
            {/* Campaign Score Breakdown */}
            {data.score && (
              <section className="rounded-lg border border-border bg-elevated/60 p-4">
                <div className="flex items-center justify-between mb-2">
                  <div>
                    <div className="text-xs text-zinc-400">Campaign score · {data.score.campaign_name}</div>
                    <div className="flex items-center gap-2 mt-1">
                      <span className={`text-2xl font-mono font-semibold ${scoreColor(data.score.overall_score)}`}>
                        {data.score.overall_score.toFixed(1)}
                      </span>
                      <PriorityBadge priority={data.score.outreach_priority} />
                    </div>
                  </div>
                  <div className="text-[11px] text-zinc-500 font-mono">
                    {formatShortDate(data.score.calculated_at)}
                  </div>
                </div>
                <p className="text-xs text-zinc-300 leading-relaxed mb-3">{data.score.rationale}</p>
                <div className="grid grid-cols-1 gap-2">
                  {Object.entries(data.score.breakdown || {}).map(([dim, info]) => (
                    <div key={dim} className="flex items-center justify-between gap-3 rounded bg-canvas/70 border border-border/70 px-3 py-2">
                      <div className="min-w-0">
                        <div className="text-[11px] font-medium text-zinc-200 capitalize">
                          {dim.replace(/_/g, " ")} <span className="text-zinc-500 font-mono">({Math.round((info.weight || 0) * 100)}%)</span>
                        </div>
                        <div className="text-[11px] text-zinc-400 truncate">{info.reason}</div>
                      </div>
                      <span className={`font-mono text-sm font-semibold ${scoreColor(info.score)}`}>
                        {Math.round(info.score)}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* Emails & Verification */}
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2.5">
                Email Intelligence ({data.emails.length})
              </h3>
              {data.emails.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border p-4 text-xs text-zinc-400">
                  No discovered or inferred email attached yet. This person is classified as{" "}
                  <strong className="text-zinc-200">Unknown</strong> email — high-authority contacts remain ranked for manual review.
                </div>
              ) : (
                <div className="space-y-3">
                  {data.emails.map((em) => (
                    <div key={em.id} className="rounded-lg border border-border bg-elevated/40 p-3.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="font-mono text-sm text-zinc-100">{em.address}</div>
                        <div className="flex items-center gap-2">
                          <EmailTypeBadge type={em.classification} isRole={em.is_role_address} />
                          <VerificationBadge status={em.verification_status} />
                        </div>
                      </div>
                      <div className="text-[11px] text-zinc-400 mt-1.5">
                        {em.association_note || "Observed directly on source page"}
                        {em.pattern_used ? ` · Pattern: ${em.pattern_used} (support: ${em.pattern_support_count})` : ""}
                      </div>
                      <div className="flex items-center justify-between mt-2.5 pt-2.5 border-t border-border/60">
                        <div className="text-[11px] text-zinc-500 font-mono">
                          Confidence: {Math.round(em.contact_confidence)}% · Checked: {formatShortDate(em.last_checked_at)}
                        </div>
                        <div className="flex items-center gap-1.5">
                          {em.source_url && (
                            <a
                              href={em.source_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800"
                            >
                              Source <ExternalLink className="h-3 w-3" />
                            </a>
                          )}
                          <button
                            onClick={() => handleVerify(em.id)}
                            disabled={busyId === em.id}
                            className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                          >
                            {busyId === em.id ? <RefreshCw className="h-3 w-3 animate-spin" /> : <ShieldCheck className="h-3 w-3" />}
                            Re-verify
                          </button>
                          {!em.is_suppressed && (
                            <button
                              onClick={() => handleSuppress(em.address, em.id)}
                              disabled={busyId === em.id}
                              className="inline-flex items-center gap-1 rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                            >
                              <Ban className="h-3 w-3" />
                              Suppress
                            </button>
                          )}
                        </div>
                      </div>
                      {em.verifications.length > 0 && (() => {
                        const v = em.verifications[0];
                        const raw = (v.raw_result || {}) as Record<string, unknown>;
                        const pg = raw.pingutil as Record<string, unknown> | null | undefined;
                        const src = String(raw.verification_source || v.provider || "local_dns");
                        const srcLabel =
                          src === "pingutil"
                            ? "Pingutil API"
                            : src === "local_smtp+pingutil"
                            ? "Local SMTP + Pingutil"
                            : src === "local_smtp"
                            ? "Local SMTP"
                            : "Local DNS / MX";
                        return (
                          <div className="mt-2.5 rounded bg-canvas/70 border border-border/60 p-2.5 text-[11px] font-mono text-zinc-400 space-y-2">
                            <div className="flex items-center justify-between gap-2 pb-1.5 border-b border-border/50">
                              <span className="text-[10px] uppercase tracking-wider text-zinc-500">Verification Source</span>
                              <span className="rounded border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] text-indigo-300">
                                {srcLabel}
                              </span>
                            </div>
                            <div className="flex flex-wrap gap-x-4 gap-y-1">
                              <span>Syntax: {v.syntax_ok ? "OK" : "FAIL"}</span>
                              <span>DNS: {v.dns_ok ? "OK" : "FAIL"}</span>
                              <span>MX: {v.mx_ok ? "OK" : "NONE"}</span>
                              <span>Provider: {v.mail_provider || "—"}</span>
                              <span>SMTP: {v.smtp_status}</span>
                              <span>Catch-all: {v.catch_all_status}</span>
                              <span>Disposable: {v.is_disposable ? "YES" : "No"}</span>
                              <span>SPF: {raw.has_spf ? "Yes" : "No"}</span>
                              <span>DMARC: {raw.has_dmarc ? "Yes" : "No"}</span>
                            </div>
                            {pg && (
                              <div className="rounded border border-border/70 bg-elevated/40 p-2 space-y-1">
                                <div className="flex items-center justify-between">
                                  <span className="text-[10px] uppercase tracking-wider text-zinc-400">Pingutil Result</span>
                                  {pg.ok ? (
                                    <span className="text-[10px] text-zinc-200">
                                      status: <strong className="uppercase">{String(pg.status)}</strong>
                                      {pg.score !== null && pg.score !== undefined ? ` · score: ${String(pg.score)}/100` : ""}
                                    </span>
                                  ) : (
                                    <span className="text-[10px] text-amber-300">{String(pg.error || "error")}</span>
                                  )}
                                </div>
                                {pg.ok ? (
                                  <div className="text-[10px] text-zinc-400 flex flex-wrap gap-x-3 gap-y-0.5">
                                    {Boolean(pg.reason) && <span>Reason: {String(pg.reason)}</span>}
                                    {Boolean(pg.did_you_mean) && <span className="text-amber-300">Did you mean: {String(pg.did_you_mean)}</span>}
                                    {Boolean(pg.cached) && <span className="text-zinc-500">cached</span>}
                                  </div>
                                ) : (
                                  <div className="text-[10px] text-amber-300/90 font-sans">{String(pg.error_message || "")}</div>
                                )}
                              </div>
                            )}
                            {v.mx_records?.length > 0 && (
                              <div className="text-[10px] text-zinc-500 truncate">
                                MX: {v.mx_records.slice(0, 3).join(", ")}
                              </div>
                            )}
                            {Array.isArray(raw.verified_checks) && (
                              <div className="flex flex-wrap gap-1 pt-0.5">
                                {(raw.verified_checks as string[]).map((chk) => (
                                  <span key={chk} className="rounded bg-emerald-500/10 border border-emerald-500/25 px-1.5 py-0.5 text-[10px] text-emerald-300">
                                    ✓ {chk}
                                  </span>
                                ))}
                              </div>
                            )}
                            {Array.isArray(raw.unverified_checks) && (raw.unverified_checks as string[]).length > 0 && (
                              <div className="flex flex-wrap gap-1 pt-0.5">
                                {(raw.unverified_checks as string[]).map((chk) => (
                                  <span key={chk} className="rounded bg-zinc-800 border border-zinc-700 px-1.5 py-0.5 text-[10px] text-zinc-400">
                                    — {chk}
                                  </span>
                                ))}
                              </div>
                            )}
                            {Boolean(raw.limitation) && (
                              <div className="font-sans text-[11px] text-amber-300/90 border-t border-border/50 pt-1.5">
                                {String(raw.limitation)}
                              </div>
                            )}
                          </div>
                        );
                      })()}
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Role & Source Evidence */}
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2.5">
                Employment & Source Claims ({data.employments.length})
              </h3>
              <div className="space-y-2.5">
                {data.employments.map((emp, idx) => (
                  <div key={idx} className="rounded-lg border border-border bg-elevated/30 p-3.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="text-sm font-medium text-zinc-100">{emp.title}</div>
                      <span className="text-[11px] font-mono text-zinc-500">
                        {emp.department} · {emp.seniority}
                      </span>
                    </div>
                    {emp.excerpt && (
                      <blockquote className="mt-2 border-l-2 border-indigo-500/50 pl-3 text-xs text-zinc-300 italic">
                        “{emp.excerpt}”
                      </blockquote>
                    )}
                    <div className="flex flex-wrap items-center justify-between gap-2 mt-2 text-[11px] text-zinc-500">
                      {emp.source ? (
                        <a
                          href={emp.source.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-indigo-400 hover:underline truncate max-w-[380px]"
                        >
                          <FileText className="h-3 w-3 shrink-0" />
                          {emp.source.url}
                        </a>
                      ) : (
                        <span>No source URL recorded</span>
                      )}
                      <span className="font-mono">
                        {emp.source?.crawl_provider || "unknown"} · {formatShortDate(emp.observed_at)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* Atomic Claims Ledger */}
            {data.claims.length > 0 && (
              <section>
                <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2.5">
                  Claim Provenance Log ({data.claims.length})
                </h3>
                <div className="rounded-lg border border-border divide-y divide-border/70">
                  {data.claims.slice(0, 10).map((cl, idx) => (
                    <div key={idx} className="px-3 py-2 text-xs flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <span className="font-mono text-[10px] uppercase text-zinc-500 mr-2">{cl.extraction_method}</span>
                        <span className="text-zinc-200">{cl.claim_value}</span>
                      </div>
                      <span className="font-mono text-[11px] text-zinc-500 shrink-0">
                        {Math.round(cl.confidence * 100)}%
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
