import type { ResearchRunCounts } from "./types";

const ZERO_COUNTS: ResearchRunCounts = {
  assets_analyzed: 0,
  anomalies_detected: 0,
  opportunities_identified: 0,
  hypotheses_generated: 0,
  novel_hypotheses: 0,
  memory_matches: 0,
  followups_generated: 0,
  follow_ups_created: 0,
  followups_executed: 0,
  hypotheses_advanced_to_backtesting: 0,
  strategies_backtested: 0,
  passed_validation: 0,
  promising: 0,
  needs_more_research: 0,
  rejected: 0,
  duplicates_skipped: 0,
  duplicate_rejected: 0,
  insufficient_evidence: 0,
  invalid_hypotheses: 0,
};

/** Fill missing count fields with 0 for older API payloads. */
export function normalizeCounts(
  counts: Partial<ResearchRunCounts> | null | undefined,
): ResearchRunCounts {
  return { ...ZERO_COUNTS, ...(counts ?? {}) };
}
