"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";
import type { HumanReviewAction } from "@/lib/types";

interface ReviewActionsProps {
  hypothesisId: string;
}

const ACTIONS: { action: HumanReviewAction; label: string; tone: string }[] = [
  {
    action: "APPROVE",
    label: "Approve",
    tone: "border-accent/50 text-accent hover:bg-accent/10",
  },
  {
    action: "REQUEST_MORE_RESEARCH",
    label: "Request more research",
    tone: "border-amber-700/60 text-amber-300 hover:bg-amber-950/40",
  },
  {
    action: "DISMISS",
    label: "Dismiss",
    tone: "border-red-800/60 text-red-300 hover:bg-red-950/30",
  },
];

export function ReviewActions({ hypothesisId }: ReviewActionsProps) {
  const router = useRouter();
  const [notes, setNotes] = useState("");
  const [loading, setLoading] = useState<HumanReviewAction | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(action: HumanReviewAction) {
    setLoading(action);
    setError(null);
    setResult(null);
    try {
      const res = await api.reviewHypothesis(
        hypothesisId,
        action,
        notes.trim() || undefined,
      );
      setResult(res.message);
      router.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Review failed");
    } finally {
      setLoading(null);
    }
  }

  return (
    <section className="space-y-3 border-t border-ink-700 pt-6">
      <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
        Human review
      </h2>
      <label className="block space-y-1.5">
        <span className="text-xs text-ink-400">Notes (optional)</span>
        <textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          rows={3}
          className="w-full border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-600 focus:border-accent/50 focus:outline-none"
          placeholder="Context for this decision…"
        />
      </label>
      <div className="flex flex-wrap gap-2">
        {ACTIONS.map(({ action, label, tone }) => (
          <button
            key={action}
            type="button"
            disabled={loading !== null}
            onClick={() => submit(action)}
            className={`border px-3 py-1.5 text-sm disabled:opacity-50 ${tone}`}
          >
            {loading === action ? "Saving…" : label}
          </button>
        ))}
      </div>
      {result ? <p className="text-xs text-accent-dim">{result}</p> : null}
      {error ? <p className="text-xs text-red-300">{error}</p> : null}
    </section>
  );
}
