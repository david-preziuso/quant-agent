import Link from "next/link";
import { ExperimentHistory } from "@/components/ExperimentHistory";
import { api } from "@/lib/api";
import type { ExperimentHistoryResponse } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function HistoryPage() {
  let data: ExperimentHistoryResponse | null = null;
  let error: string | null = null;
  try {
    data = await api.listExperiments();
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  }

  return (
    <div className="space-y-6">
      <div className="text-xs text-ink-500">
        <Link href="/" className="hover:text-ink-300">
          Overview
        </Link>
        <span className="mx-2 text-ink-700">/</span>
        <span className="font-mono text-ink-400">experiments</span>
      </div>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-ink-100">Experiments</h1>
        <p className="mt-1 max-w-3xl text-sm text-ink-400">
          Every backtest the agent has run, with its evidence checks and the methodology version
          it was measured under. Ideas tested more than once are grouped, so you can see how the
          evidence changed as the methodology improved.
        </p>
      </div>
      {error ? (
        <div className="rounded border border-red-800/60 bg-red-950/40 p-4 text-sm text-red-300">
          Could not load experiments: {error}
        </div>
      ) : data ? (
        <ExperimentHistory data={data} />
      ) : null}
    </div>
  );
}
