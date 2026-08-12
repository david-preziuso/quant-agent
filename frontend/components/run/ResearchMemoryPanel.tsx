import Link from "next/link";
import { EmptyState } from "@/components/run/EmptyState";
import {
  badgeClass,
  evaluationStatusLabel,
  pipelineOutcomeLabel,
  shortId,
  statusTone,
} from "@/lib/format";
import { countValue, isRunActive } from "@/lib/runPipeline";
import type {
  HypothesisArtifact,
  RecommendedResearch,
  ResearchRunCounts,
  ResearchRunState,
} from "@/lib/types";

export interface MemoryMatchItem {
  hypothesisId: string;
  currentTitle: string;
  currentSymbol: string | null;
  priorTitle: string | null;
  priorSymbol: string | null;
  similarity: number | null;
  priorOutcome: string | null;
  unresolved: string | null;
  action: string;
  followUpTitle: string | null;
}

function asString(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v : null;
}

function asNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export function buildMemoryMatches(
  artifacts: HypothesisArtifact[],
  recommendations: RecommendedResearch[] = [],
): MemoryMatchItem[] {
  const items: MemoryMatchItem[] = [];
  const memoryOutcomes = new Set([
    "SKIPPED_DUPLICATE",
    "FOLLOW_UP_CREATED",
    "DUPLICATE_REJECTED",
  ]);

  for (const a of artifacts) {
    const outcome = a.pipeline_outcome || "";
    if (!memoryOutcomes.has(outcome)) continue;
    const h = a.hypothesis;
    const meta = (h.memory_metadata || {}) as Record<string, unknown>;
    const lineage = (h.lineage || {}) as Record<string, unknown>;
    const currentSymbol = h.asset_universe[0] || null;
    const priorSymbol =
      asString(meta.previous_symbol) ||
      asString(lineage.matched_prior_symbol) ||
      null;
    items.push({
      hypothesisId: h.hypothesis_id,
      currentTitle: h.title,
      currentSymbol,
      priorTitle:
        asString(meta.previous_title) ||
        asString(lineage.matched_prior_title) ||
        null,
      priorSymbol,
      similarity:
        asNumber(meta.similarity_score) ||
        asNumber(lineage.similarity_score),
      priorOutcome:
        asString(meta.previous_classification) ||
        asString(lineage.prior_conclusion),
      unresolved:
        asString(meta.unresolved_reason) ||
        asString(lineage.unresolved_reason) ||
        a.pipeline_reason,
      action: pipelineOutcomeLabel(outcome),
      followUpTitle:
        asString(meta.follow_up_title) || asString(lineage.follow_up_kind),
    });
  }

  // Supplement from recommendations with similarity metrics
  if (items.length === 0) {
    for (const rec of recommendations) {
      const sim = rec.grounded_metrics?.similarity_score;
      if (sim == null && !rec.title.toLowerCase().includes("follow")) continue;
      items.push({
        hypothesisId: rec.source_hypothesis_id || rec.recommendation_id,
        currentTitle: rec.title,
        currentSymbol: null,
        priorTitle: null,
        priorSymbol: null,
        similarity: typeof sim === "number" ? sim : null,
        priorOutcome: rec.source_classification,
        unresolved: rec.rationale,
        action: rec.status,
        followUpTitle: rec.title,
      });
    }
  }

  return items;
}

interface ResearchMemoryPanelProps {
  matches: MemoryMatchItem[];
  counts: ResearchRunCounts;
  state: ResearchRunState;
  recommendations?: RecommendedResearch[];
}

export function ResearchMemoryPanel({
  matches,
  counts,
  state,
  recommendations = [],
}: ResearchMemoryPanelProps) {
  const matchCount =
    countValue(counts, "memory_matches") ||
    countValue(counts, "duplicates_skipped") ||
    matches.length;
  const followups =
    countValue(counts, "followups_generated") ||
    countValue(counts, "follow_ups_created") ||
    recommendations.length;
  const active = isRunActive(state);

  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="ql-section-label">Research Memory</h2>
        <span className="font-mono text-[11px] text-ink-500">
          {matchCount} match{matchCount === 1 ? "" : "es"}
          {followups > 0 ? ` · ${followups} follow-up${followups === 1 ? "" : "s"}` : ""}
        </span>
      </div>

      {matches.length === 0 ? (
        <EmptyState
          title={
            active
              ? "Searching Research Memory…"
              : "No prior research matches for this run."
          }
          description={
            active
              ? "Near-duplicate detection runs after hypotheses are generated."
              : undefined
          }
        />
      ) : (
        <ul className="space-y-4">
          {matches.slice(0, 5).map((m) => (
            <li key={`${m.hypothesisId}-${m.priorTitle || m.action}`} className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                {m.similarity != null ? (
                  <span className="font-mono text-[11px] text-accent">
                    {Math.round(m.similarity * 100)}% match
                  </span>
                ) : null}
                {m.priorOutcome ? (
                  <span
                    className={`inline-flex rounded-full border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wide ${badgeClass(statusTone(m.priorOutcome))}`}
                  >
                    {evaluationStatusLabel(m.priorOutcome)}
                  </span>
                ) : null}
              </div>
              <Link
                href={`/hypotheses/${m.hypothesisId}`}
                className="block text-sm text-ink-100 hover:text-accent"
              >
                {m.priorTitle || m.currentTitle}
              </Link>
              {m.currentSymbol && m.priorSymbol && m.currentSymbol !== m.priorSymbol ? (
                <p className="font-mono text-[11px] text-ink-500">
                  Current: {m.currentSymbol}
                  <span className="text-ink-700"> · </span>
                  Matched: {m.priorSymbol}
                </p>
              ) : m.currentSymbol ? (
                <p className="font-mono text-[11px] text-ink-500">
                  Symbol {m.currentSymbol}
                </p>
              ) : null}
              {m.unresolved ? (
                <p className="text-xs leading-relaxed text-ink-400 line-clamp-2">
                  {m.unresolved}
                </p>
              ) : null}
              <p className="text-[11px] text-ink-500">
                → {m.followUpTitle || m.action}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Full-tab memory list */
export function ResearchMemoryList({
  matches,
}: {
  matches: MemoryMatchItem[];
}) {
  if (matches.length === 0) {
    return (
      <EmptyState title="No Research Memory matches for this run." />
    );
  }
  return (
    <ul className="divide-y divide-ink-800">
      {matches.map((m) => (
        <li key={m.hypothesisId} className="space-y-2 py-4">
          <div className="flex flex-wrap items-center gap-2">
            {m.similarity != null ? (
              <span className="font-mono text-sm text-accent">
                {(m.similarity * 100).toFixed(0)}% similarity
              </span>
            ) : null}
            {m.priorOutcome ? (
              <span
                className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${badgeClass(statusTone(m.priorOutcome))}`}
              >
                {evaluationStatusLabel(m.priorOutcome)}
              </span>
            ) : null}
          </div>
          <Link
            href={`/hypotheses/${m.hypothesisId}`}
            className="text-base text-ink-100 hover:text-accent"
          >
            {m.currentTitle}
          </Link>
          {m.priorTitle ? (
            <p className="text-sm text-ink-400">
              Matched prior: {m.priorTitle}
              {m.priorSymbol ? ` (${m.priorSymbol})` : ""}
            </p>
          ) : null}
          {m.currentSymbol && m.priorSymbol && m.currentSymbol !== m.priorSymbol ? (
            <p className="font-mono text-xs text-ink-500">
              Current hypothesis symbol {m.currentSymbol} · matched research{" "}
              {m.priorSymbol}
            </p>
          ) : null}
          {m.unresolved ? (
            <p className="max-w-3xl text-sm text-ink-300">{m.unresolved}</p>
          ) : null}
          <p className="text-xs text-ink-500">
            Action: {m.action}
            {m.followUpTitle ? ` — ${m.followUpTitle}` : ""}
            <span className="ml-2 font-mono text-ink-600">
              {shortId(m.hypothesisId)}
            </span>
          </p>
        </li>
      ))}
    </ul>
  );
}
