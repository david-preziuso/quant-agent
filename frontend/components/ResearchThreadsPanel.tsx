"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";
import type { ResearchQueueItem, ResearchThread } from "@/lib/types";
import { badgeClass, priorityTone } from "@/lib/format";

interface ResearchThreadsPanelProps {
  threads: ResearchThread[];
  queue: ResearchQueueItem[];
}

export function ResearchThreadsPanel({ threads, queue }: ResearchThreadsPanelProps) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);

  async function cancel(id: string) {
    setBusy(id);
    try {
      await api.cancelQueueItem(id);
      router.refresh();
    } finally {
      setBusy(null);
    }
  }

  if (threads.length === 0 && queue.length === 0) return null;

  return (
    <section className="space-y-6 border-t border-ink-800 pt-6">
      {threads.length > 0 ? (
        <div className="space-y-4">
          <div>
            <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
              Research Threads
            </h2>
            <p className="mt-1 max-w-2xl text-xs text-ink-500">
              Evolution of follow-up research from the same root opportunity or
              hypothesis across generations.
            </p>
          </div>
          <ul className="space-y-4">
            {threads.slice(0, 8).map((t) => (
              <li key={t.research_thread_id} className="space-y-1 border-b border-ink-800/60 pb-4">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    {t.symbol ? (
                      <span className="font-mono text-sm text-accent">{t.symbol}</span>
                    ) : null}
                    <span className="text-sm text-ink-100">{t.title}</span>
                  </div>
                  <span className="font-mono text-[10px] uppercase tracking-wide text-ink-500">
                    {t.status}
                  </span>
                </div>
                <div className="flex flex-wrap gap-4 font-mono text-[11px] text-ink-500">
                  {t.research_opportunity_score != null ? (
                    <span>Opportunity {t.research_opportunity_score}/100</span>
                  ) : null}
                  <span>Experiments {t.experiment_count}</span>
                  <span>Generation {t.current_generation}</span>
                  {t.latest_classification ? (
                    <span>{String(t.latest_classification)}</span>
                  ) : null}
                </div>
                {t.latest_learning ? (
                  <p className="text-xs leading-relaxed text-ink-400">{t.latest_learning}</p>
                ) : null}
                {t.next_queued_title ? (
                  <p className="text-xs text-ink-500">
                    Next queued: <span className="text-ink-300">{t.next_queued_title}</span>
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {queue.length > 0 ? (
        <div className="space-y-3">
          <h3 className="text-xs font-medium uppercase tracking-wider text-ink-500">
            Research Queue
          </h3>
          <ul className="space-y-3">
            {queue.slice(0, 10).map((q) => (
              <li
                key={q.queue_item_id}
                className="flex flex-wrap items-start justify-between gap-3"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(priorityTone(q.priority))}`}
                    >
                      {q.priority}
                    </span>
                    <span className="font-mono text-[10px] uppercase text-ink-500">
                      {q.status}
                    </span>
                    <span className="font-mono text-[10px] text-ink-600">
                      gen {q.research_generation}
                    </span>
                  </div>
                  <p className="max-w-2xl text-xs leading-relaxed text-ink-400">
                    {q.selection_reason || "Queued follow-up experiment"}
                  </p>
                </div>
                {q.status === "QUEUED" ? (
                  <button
                    type="button"
                    disabled={busy === q.queue_item_id}
                    onClick={() => cancel(q.queue_item_id)}
                    className="border border-ink-700 px-2 py-1 font-mono text-[10px] uppercase tracking-wide text-ink-400 hover:text-ink-200 disabled:opacity-50"
                  >
                    Cancel
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
