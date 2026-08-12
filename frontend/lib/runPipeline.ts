/** Run-stage helpers for pipeline visualization (frontend-only). */

import type { ResearchRunCounts, ResearchRunState } from "./types";

export type PipelineStageKey =
  | "assets_analyzed"
  | "anomalies_detected"
  | "opportunities_identified"
  | "hypotheses_generated"
  | "memory_matches"
  | "followups_executed"
  | "strategies_backtested";

export type PipelineStageStatus =
  | "complete"
  | "active"
  | "pending"
  | "skipped"
  | "failed";

export interface PipelineStageDef {
  key: PipelineStageKey;
  label: string;
  shortLabel: string;
  tab?: string;
}

export const PIPELINE_STAGES: PipelineStageDef[] = [
  { key: "assets_analyzed", label: "Assets", shortLabel: "Assets", tab: "overview" },
  {
    key: "anomalies_detected",
    label: "Anomalies",
    shortLabel: "Anomalies",
    tab: "anomalies",
  },
  {
    key: "opportunities_identified",
    label: "Opportunities",
    shortLabel: "Opps",
    tab: "opportunities",
  },
  {
    key: "hypotheses_generated",
    label: "Hypotheses",
    shortLabel: "Hyps",
    tab: "hypotheses",
  },
  {
    key: "memory_matches",
    label: "Memory Matches",
    shortLabel: "Memory",
    tab: "memory",
  },
  {
    key: "followups_executed",
    label: "Experiments",
    shortLabel: "Expts",
    tab: "experiments",
  },
  {
    key: "strategies_backtested",
    label: "Results",
    shortLabel: "Results",
    tab: "experiments",
  },
];

const STATE_TO_STAGE_INDEX: Partial<Record<ResearchRunState, number>> = {
  PENDING: 0,
  MONITORING: 1,
  OPPORTUNITIES_DETECTED: 2,
  HYPOTHESES_GENERATED: 3,
  RESEARCH_PLANNED: 4,
  BACKTESTING: 5,
  EVALUATING: 6,
  REPORTING: 6,
  COMPLETED: 7,
  FAILED: -1,
  REJECTED: -1,
};

export function isRunActive(state: ResearchRunState): boolean {
  return !["COMPLETED", "FAILED", "REJECTED"].includes(state);
}

export function isRunTerminal(state: ResearchRunState): boolean {
  return ["COMPLETED", "FAILED", "REJECTED"].includes(state);
}

export function displayRunStatus(
  state: ResearchRunState,
): "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" {
  if (state === "PENDING") return "PENDING";
  if (state === "COMPLETED") return "COMPLETED";
  if (state === "FAILED" || state === "REJECTED") return "FAILED";
  return "RUNNING";
}

export function stageStatusLabel(state: ResearchRunState): string {
  switch (state) {
    case "PENDING":
      return "Initializing research run…";
    case "MONITORING":
      return "Detecting anomalies across the asset universe…";
    case "OPPORTUNITIES_DETECTED":
      return "Ranking research opportunities…";
    case "HYPOTHESES_GENERATED":
      return "Generating and validating hypotheses…";
    case "RESEARCH_PLANNED":
      return "Planning experiments…";
    case "BACKTESTING":
      return "Running deterministic backtests…";
    case "EVALUATING":
      return "Evaluating experiment evidence…";
    case "REPORTING":
      return "Writing research reports…";
    case "COMPLETED":
      return "Research cycle complete";
    case "FAILED":
      return "Research cycle failed";
    case "REJECTED":
      return "Research cycle rejected";
    default:
      return "Research in progress…";
  }
}

export function activeStageIndex(state: ResearchRunState): number {
  const idx = STATE_TO_STAGE_INDEX[state];
  if (idx === undefined) return 0;
  return idx;
}

export function countValue(
  counts: ResearchRunCounts,
  key: keyof ResearchRunCounts,
): number {
  const v = counts[key];
  return typeof v === "number" ? v : 0;
}

export function resolveStageStatus(
  stageIndex: number,
  state: ResearchRunState,
  count: number,
): PipelineStageStatus {
  if (state === "FAILED" || state === "REJECTED") {
    const active = activeStageIndex(state);
    if (stageIndex === Math.max(0, active)) return "failed";
    if (count > 0 || stageIndex < activeStageIndex("COMPLETED")) {
      // completed stages before failure still show complete if they have counts
    }
  }
  if (state === "COMPLETED") {
    return count > 0 || stageIndex <= 3 ? "complete" : count > 0 ? "complete" : "skipped";
  }
  const active = activeStageIndex(state);
  if (state === "FAILED" || state === "REJECTED") {
    if (stageIndex < Math.max(active, 0)) return count > 0 ? "complete" : "pending";
    if (stageIndex === Math.max(active, 0)) return "failed";
    return "pending";
  }
  if (stageIndex < active) return "complete";
  if (stageIndex === active) return "active";
  return "pending";
}

export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const totalSec = Math.floor(ms / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function formatElapsed(
  startedAt: string | null | undefined,
  completedAt?: string | null,
  nowMs: number = Date.now(),
): string {
  if (!startedAt) return "—";
  const start = new Date(startedAt).getTime();
  if (Number.isNaN(start)) return "—";
  const end = completedAt ? new Date(completedAt).getTime() : nowMs;
  if (Number.isNaN(end)) return "—";
  return formatDuration(end - start);
}

export function friendlyAgentLabel(agentName: string): string {
  const map: Record<string, string> = {
    MonitoringAgent: "Market monitoring",
    HypothesisGenerationAgent: "Hypothesis generation",
    ResearchMemory: "Research Memory",
    ResearchMemoryAgent: "Research Memory",
    ValidationAgent: "Hypothesis validation",
    PlanningAgent: "Experiment planning",
    BacktestingAgent: "Backtesting",
    EvaluationCriticAgent: "Evidence evaluation",
    ReportingAgent: "Report writing",
    FollowUpIntake: "Follow-up intake",
  };
  return map[agentName] || agentName.replace(/Agent$/i, "").replace(/([a-z])([A-Z])/g, "$1 $2");
}
