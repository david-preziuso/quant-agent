import type {
  AgentActivityStatus,
  AnomalyType,
  EvaluationStatus,
  HypothesisPipelineOutcome,
  OpportunityPriority,
  ResearchRunState,
} from "./types";

export function shortId(id: string, len = 8): string {
  return id.slice(0, len);
}

export function signalStrength(severity: number, strength?: number): number {
  if (typeof strength === "number" && Number.isFinite(strength)) {
    return Math.max(0, Math.min(100, Math.round(strength)));
  }
  return Math.max(0, Math.min(100, Math.round(severity * 100)));
}

export function anomalyTypeLabel(type: AnomalyType | string): string {
  switch (type) {
    case "UNUSUALLY_HIGH_VOLUME":
      return "Unusually high volume";
    case "UNUSUALLY_LOW_VOLUME":
      return "Unusually low volume";
    case "ABNORMAL_VOLUME":
      return "Abnormal volume";
    case "MOMENTUM":
      return "Momentum";
    case "VOLATILITY_SPIKE":
      return "Volatility spike";
    case "LARGE_PRICE_MOVE":
      return "Large price move";
    default:
      return String(type).replace(/_/g, " ").toLowerCase();
  }
}

export function pipelineOutcomeLabel(outcome: HypothesisPipelineOutcome | string): string {
  switch (outcome) {
    case "INVALID_HYPOTHESIS":
      return "Invalid Hypothesis";
    case "INSUFFICIENT_EVIDENCE":
      return "Insufficient Evidence";
    case "SKIPPED_DUPLICATE":
      return "Skipped Duplicate";
    case "FOLLOW_UP_CREATED":
      return "Follow-up Created";
    case "DUPLICATE_REJECTED":
      return "Duplicate Rejected";
    case "NEEDS_MORE_RESEARCH":
      return "Needs More Research";
    case "REJECTED_BEFORE_BACKTESTING":
      return "Rejected Before Backtesting";
    case "RESEARCH_PLANNING_FAILED":
      return "Research Planning Failed";
    case "INSUFFICIENT_DATA":
      return "Insufficient Data";
    case "BACKTEST_FAILED":
      return "Backtest Failed";
    case "ADVANCED_TO_BACKTESTING":
      return "Advanced to Backtesting";
    default:
      return String(outcome)
        .replace(/_/g, " ")
        .toLowerCase()
        .replace(/\b\w/g, (c) => c.toUpperCase());
  }
}

export function evaluationStatusLabel(status: EvaluationStatus | string): string {
  switch (status) {
    case "INSUFFICIENT_EVIDENCE":
      return "Insufficient Evidence";
    case "NEEDS_MORE_RESEARCH":
      return "Needs More Research";
    case "PROMISING":
      return "Promising";
    case "REJECTED":
      return "Rejected";
    default:
      return String(status).replace(/_/g, " ");
  }
}

/** AI hypothesis confidence is 0–1; display as integer /100. */
export function aiConfidenceOutOf100(confidence: number): number {
  if (!Number.isFinite(confidence)) return 0;
  return Math.max(0, Math.min(100, Math.round(confidence * 100)));
}

/** Empirical validation score is already 0–100. */
export function validationScoreOutOf100(score: number): number {
  if (!Number.isFinite(score)) return 0;
  return Math.max(0, Math.min(100, Math.round(score)));
}

export function pipelineOutcomeTone(
  outcome: HypothesisPipelineOutcome | string | null | undefined,
): "neutral" | "active" | "ok" | "bad" | "warn" {
  switch (outcome) {
    case "PROMISING":
      return "ok";
    case "NEEDS_MORE_RESEARCH":
    case "INSUFFICIENT_EVIDENCE":
      return "warn";
    case "REJECTED":
    case "REJECTED_BEFORE_BACKTESTING":
    case "RESEARCH_PLANNING_FAILED":
    case "INSUFFICIENT_DATA":
    case "BACKTEST_FAILED":
    case "INVALID_HYPOTHESIS":
      return "bad";
    case "ADVANCED_TO_BACKTESTING":
    case "GENERATED":
      return "active";
    case "SKIPPED_DUPLICATE":
    case "FOLLOW_UP_CREATED":
    case "DUPLICATE_REJECTED":
      return "neutral";
    default:
      return "neutral";
  }
}

export function priorityTone(
  priority: OpportunityPriority,
): "neutral" | "active" | "ok" | "bad" | "warn" {
  switch (priority) {
    case "HIGH":
      return "warn";
    case "MEDIUM":
      return "active";
    default:
      return "neutral";
  }
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatPct(n: number): string {
  return `${(n * 100).toFixed(0)}%`;
}

export function stateTone(
  state: ResearchRunState,
): "neutral" | "active" | "ok" | "bad" {
  if (state === "COMPLETED") return "ok";
  if (state === "FAILED" || state === "REJECTED") return "bad";
  if (state === "PENDING") return "neutral";
  return "active";
}

export function statusTone(
  status: AgentActivityStatus | EvaluationStatus | string,
): "neutral" | "active" | "ok" | "bad" | "warn" {
  switch (status) {
    case "SUCCEEDED":
    case "PROMISING":
    case "promising":
      return "ok";
    case "FAILED":
    case "REJECTED":
    case "rejected":
    case "invalid_hypotheses":
      return "bad";
    case "RETRYING":
    case "STARTED":
      return "active";
    case "NEEDS_MORE_RESEARCH":
    case "needs_more_research":
    case "INSUFFICIENT_EVIDENCE":
    case "insufficient_evidence":
      return "warn";
    default:
      return "neutral";
  }
}

export function badgeClass(tone: "neutral" | "active" | "ok" | "bad" | "warn"): string {
  switch (tone) {
    case "ok":
      return "bg-accent-muted/30 text-accent border-accent/40";
    case "bad":
      return "bg-red-950/50 text-red-300 border-red-800/60";
    case "active":
      return "bg-sky-950/40 text-sky-300 border-sky-800/50";
    case "warn":
      return "bg-amber-950/40 text-amber-300 border-amber-800/50";
    default:
      return "bg-ink-700/60 text-ink-300 border-ink-600";
  }
}
