"use client";

import { barColor, scoreColor } from "@/lib/api";

export function EmailTypeBadge({ type, isRole }: { type: string; isRole?: boolean }) {
  const t = (type || "unknown").toLowerCase();
  const styles: Record<string, string> = {
    discovered: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    inferred: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    unknown: "bg-zinc-800/80 text-zinc-400 border-zinc-700",
    suppressed: "bg-rose-500/10 text-rose-300 border-rose-500/30",
  };
  const labels: Record<string, string> = {
    discovered: "Discovered",
    inferred: "Inferred",
    unknown: "Unknown",
    suppressed: "Suppressed",
  };
  return (
    <span className="inline-flex items-center gap-1">
      <span
        className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium tracking-tight ${styles[t] || styles.unknown}`}
      >
        {labels[t] || type}
      </span>
      {isRole && (
        <span className="inline-flex items-center rounded-md border border-zinc-700 bg-zinc-800/60 px-1.5 py-0.5 text-[10px] text-zinc-400">
          Role
        </span>
      )}
    </span>
  );
}

export function VerificationBadge({ status }: { status: string }) {
  const s = (status || "not_checked").toLowerCase();
  const styles: Record<string, string> = {
    valid_looking: "text-emerald-400",
    invalid: "text-rose-400",
    risky: "text-amber-400",
    catch_all: "text-sky-400",
    unknown: "text-zinc-400",
    not_checked: "text-zinc-500",
  };
  const dots: Record<string, string> = {
    valid_looking: "bg-emerald-400",
    invalid: "bg-rose-400",
    risky: "bg-amber-400",
    catch_all: "bg-sky-400",
    unknown: "bg-zinc-500",
    not_checked: "bg-zinc-600",
  };
  const labels: Record<string, string> = {
    valid_looking: "Valid-looking",
    invalid: "Invalid",
    risky: "Risky",
    catch_all: "Catch-all / Risky",
    unknown: "Unknown",
    not_checked: "Not checked",
  };
  return (
    <span className={`inline-flex items-center gap-1.5 text-[11px] font-medium ${styles[s] || styles.not_checked}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${dots[s] || dots.not_checked}`} />
      {labels[s] || status}
    </span>
  );
}

export function PriorityBadge({ priority }: { priority: string }) {
  const p = (priority || "medium").toLowerCase();
  const styles: Record<string, string> = {
    critical: "bg-indigo-500/15 text-indigo-300 border-indigo-500/40",
    high: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    medium: "bg-zinc-800/80 text-zinc-300 border-zinc-700",
    low: "bg-zinc-900 text-zinc-500 border-zinc-800",
  };
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${styles[p] || styles.medium}`}
    >
      {p}
    </span>
  );
}

export function MiniScore({ label, value }: { label: string; value: number }) {
  return (
    <div className="flex flex-col gap-0.5 min-w-[44px]">
      <div className="flex items-baseline justify-between gap-1">
        <span className="text-[10px] text-zinc-500 uppercase">{label}</span>
        <span className={`font-mono text-[11px] font-medium ${scoreColor(value)}`}>{Math.round(value)}</span>
      </div>
      <div className="h-1 w-full rounded-full bg-zinc-800 overflow-hidden">
        <div
          className={`h-full rounded-full transition-all ${barColor(value)}`}
          style={{ width: `${Math.max(4, Math.min(100, value))}%` }}
        />
      </div>
    </div>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const s = (status || "").toLowerCase();
  const map: Record<string, string> = {
    complete: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    running: "bg-indigo-500/15 text-indigo-300 border-indigo-500/40",
    processing: "bg-indigo-500/15 text-indigo-300 border-indigo-500/40",
    queued: "bg-zinc-800 text-zinc-300 border-zinc-700",
    partial: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    needs_review: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    failed: "bg-rose-500/10 text-rose-300 border-rose-500/30",
  };
  return (
    <span className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-medium capitalize ${map[s] || map.queued}`}>
      {s.replace("_", " ")}
    </span>
  );
}
