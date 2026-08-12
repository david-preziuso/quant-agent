"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { ExportButtons } from "@/components/ExportButtons";
import { ElapsedTimer } from "@/components/run/ElapsedTimer";
import { api } from "@/lib/api";
import { isRunActive, isRunTerminal } from "@/lib/runPipeline";
import type { ResearchRunState } from "@/lib/types";

interface RunActionsProps {
  runId: string;
  state: ResearchRunState;
  startedAt: string | null;
  completedAt: string | null;
}

export function RunActions({ runId, state, startedAt, completedAt }: RunActionsProps) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const active = isRunActive(state);
  const completed = state === "COMPLETED";

  async function runAgain() {
    setBusy(true);
    setError(null);
    try {
      const res = await api.createResearchRun({ trigger: "MANUAL" });
      router.push(`/runs/${res.research_run_id}`);
      router.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start run");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col items-start gap-2 sm:items-end">
      <div className="flex flex-wrap items-center gap-2">
        {active ? (
          <div className="rounded-full border border-ink-700 bg-ink-900/80 px-3 py-1.5">
            <ElapsedTimer startedAt={startedAt} completedAt={completedAt} state={state} />
          </div>
        ) : null}
        {completed || isRunTerminal(state) ? (
          <>
            <button
              type="button"
              onClick={runAgain}
              disabled={busy}
              className="ql-focus rounded border border-ink-600 px-3 py-1.5 text-sm text-ink-200 transition-colors hover:border-ink-500 hover:text-ink-100 disabled:opacity-50"
            >
              {busy ? "Starting…" : "Run Again"}
            </button>
            {completed ? <ExportButtons runId={runId} allowRegenerate /> : null}
          </>
        ) : null}
      </div>
      {error ? <p className="text-xs text-red-300">{error}</p> : null}
    </div>
  );
}
