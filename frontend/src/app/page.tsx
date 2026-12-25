"use client";

import dynamic from "next/dynamic";

const DashboardApp = dynamic(
  () => import("@/components/DashboardApp").then((m) => m.DashboardApp),
  {
    ssr: false,
    loading: () => (
      <div className="min-h-screen bg-canvas flex items-center justify-center text-xs font-mono text-zinc-500">
        Loading Axiom...
      </div>
    ),
  }
);

export default function Home() {
  return <DashboardApp />;
}
