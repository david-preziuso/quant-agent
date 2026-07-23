/** Domain types matching backend Pydantic schemas (snake_case JSON). */

export type ResearchRunState =
  | "PENDING"
  | "MONITORING"
  | "OPPORTUNITIES_DETECTED"
  | "HYPOTHESES_GENERATED"
  | "RESEARCH_PLANNED"
  | "BACKTESTING"
  | "EVALUATING"
  | "REPORTING"
  | "COMPLETED"
  | "FAILED"
  | "REJECTED";

export type ResearchTrigger = "SCHEDULED" | "MANUAL";

export type EvaluationStatus =
  | "REJECTED"
  | "NEEDS_MORE_RESEARCH"
  | "PROMISING";

export type AgentActivityStatus =
  | "STARTED"
  | "SUCCEEDED"
  | "FAILED"
  | "RETRYING"
  | "SKIPPED";

export type HumanReviewAction =
  | "APPROVE"
  | "DISMISS"
  | "REQUEST_MORE_RESEARCH";

export type AnomalyType =
  | "ABNORMAL_VOLUME"
  | "MOMENTUM"
  | "VOLATILITY_SPIKE"
  | "LARGE_PRICE_MOVE";

export type HypothesisType =
  | "MOMENTUM"
  | "MEAN_REVERSION"
  | "VOLUME_CONFIRMED_MOMENTUM";

export interface ResearchRunCounts {
  assets_analyzed: number;
  anomalies_detected: number;
  hypotheses_generated: number;
  strategies_backtested: number;
  passed_validation: number;
  promising: number;
  needs_more_research: number;
  rejected: number;
  duplicates_skipped: number;
}

export interface ResearchRunDetail {
  research_run_id: string;
  trigger: ResearchTrigger;
  state: ResearchRunState;
  counts: ResearchRunCounts;
  ranked_finding_ids: string[];
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
  metadata: Record<string, unknown>;
}

export interface CreateResearchRunResponse {
  research_run_id: string;
  state: ResearchRunState;
  message: string;
}

export interface ResearchReport {
  report_id: string;
  hypothesis_id: string;
  research_run_id: string;
  status: EvaluationStatus;
  title: string;
  why_investigated: string;
  triggering_anomaly_summary: string;
  experiment_design: string;
  backtest_summary: string;
  benchmark_comparison: string;
  critic_evaluation: string;
  risks_and_limitations: string;
  final_assessment: string;
}

export interface ResearchBrief {
  research_run_id: string;
  state: ResearchRunState;
  headline: string;
  counts: ResearchRunCounts;
  promising_hypothesis_ids: string[];
  reports: ResearchReport[];
}

export interface AgentActivityEvent {
  activity_id: string;
  research_run_id: string;
  agent_name: string;
  status: AgentActivityStatus;
  started_at: string;
  completed_at: string | null;
  input_summary: Record<string, unknown>;
  output_summary: Record<string, unknown>;
  error: string | null;
  retry_count: number;
  decision: string | null;
}

export interface ActivityListResponse {
  research_run_id: string;
  activities: AgentActivityEvent[];
}

export interface MarketAnomaly {
  anomaly_id: string;
  symbol: string;
  anomaly_type: AnomalyType;
  severity: number;
  description: string;
  supporting_metrics: Record<string, number>;
  as_of: string | null;
}

export interface SignalCondition {
  feature: string;
  operator: string;
  value: number;
  value_high: number | null;
}

export interface Hypothesis {
  hypothesis_id: string;
  title: string;
  hypothesis_statement: string;
  rationale: string;
  hypothesis_type: HypothesisType;
  asset_universe: string[];
  signal_conditions: SignalCondition[];
  expected_behavior: string;
  holding_period: number;
  benchmark: string;
  confidence: number;
  source_anomalies: string[];
}

export interface HumanReviewResponse {
  hypothesis_id: string;
  action: HumanReviewAction;
  status: EvaluationStatus | null;
  message: string;
}
