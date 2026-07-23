"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";
import type { RecommendedResearch } from "@/lib/types";
import { badgeClass, priorityTone } from "@/lib/format";

interface RecommendedNextResearchProps {
  recommendations: RecommendedResearch[];
}

export function RecommendedNextResearch({
  recommendations,
}: RecommendedNextResearchProps) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);

  if (recommendations.length === 0) return null;

  async function queueItem(id: string) {
    setBusy(id);
    try {
      await api.queueRecommendation(id);
      router.refresh();
    } finally {
      setBusy(null);
    }
  }

  async function dismissItem(id: string) {
    setBusy(id);
    try {
      await api.dismissRecommendation(id);
      router.refresh();
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="space-y-4 border-t border-ink-800 pt-6">
      <div>
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Recommended Next Research
        </h2>
        <p className="mt-1 max-w-2xl text-xs text-ink-500">
          Follow-ups selected for a future research cycle when autonomously queued.
          Manual queue/dismiss remains available. Same-run recursion is disabled.
        </p>
      </div>
      <ul className="space-y-5">
        {recommendations.map((rec) => (
          <li key={rec.recommendation_id} className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-ink-100">{rec.title}</span>
              <span
                className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(priorityTone(rec.priority))}`}
              >
                {rec.priority}
              </span>
              <span className="font-mono text-[10px] uppercase tracking-wide text-ink-500">
                {rec.status}
              </span>
            </div>
            <p className="max-w-3xl text-sm leading-relaxed text-ink-200">
              {rec.research_question}
            </p>
            <p className="max-w-3xl text-xs leading-relaxed text-ink-400">
              <span className="text-ink-500">Rationale: </span>
              {rec.rationale}
            </p>
            {rec.selection_reason ? (
              <p className="max-w-3xl text-xs leading-relaxed text-ink-500">
                <span className="text-ink-600">Selection: </span>
                {rec.selection_reason}
              </p>
            ) : null}
            {(rec.status === "PROPOSED" || rec.status === "DEFERRED") && (
              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  disabled={busy === rec.recommendation_id}
                  onClick={() => queueItem(rec.recommendation_id)}
                  className="border border-ink-600 px-2 py-1 font-mono text-[10px] uppercase tracking-wide text-ink-200 hover:border-accent hover:text-accent disabled:opacity-50"
                >
                  Queue
                </button>
                <button
                  type="button"
                  disabled={busy === rec.recommendation_id}
                  onClick={() => dismissItem(rec.recommendation_id)}
                  className="border border-ink-700 px-2 py-1 font-mono text-[10px] uppercase tracking-wide text-ink-400 hover:text-ink-200 disabled:opacity-50"
                >
                  Dismiss
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
