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
  | "PROMISING"
  | "INSUFFICIENT_EVIDENCE";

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
  | "UNUSUALLY_HIGH_VOLUME"
  | "UNUSUALLY_LOW_VOLUME"
  | "MOMENTUM"
  | "VOLATILITY_SPIKE"
  | "LARGE_PRICE_MOVE";

export type OpportunityPriority = "HIGH" | "MEDIUM" | "LOW";

export type HypothesisPipelineOutcome =
  | "GENERATED"
  | "ADVANCED_TO_BACKTESTING"
  | "SKIPPED_DUPLICATE"
  | "FOLLOW_UP_CREATED"
  | "DUPLICATE_REJECTED"
  | "REJECTED_BEFORE_BACKTESTING"
  | "RESEARCH_PLANNING_FAILED"
  | "INSUFFICIENT_DATA"
  | "BACKTEST_FAILED"
  | "INVALID_HYPOTHESIS"
  | "INSUFFICIENT_EVIDENCE"
  | "PROMISING"
  | "NEEDS_MORE_RESEARCH"
  | "REJECTED";

export type HypothesisType =
  | "MOMENTUM"
  | "MEAN_REVERSION"
  | "VOLUME_CONFIRMED_MOMENTUM";

export interface ResearchRunCounts {
  assets_analyzed: number;
  anomalies_detected: number;
  opportunities_identified: number;
  hypotheses_generated: number;
  novel_hypotheses?: number;
  memory_matches?: number;
  followups_generated?: number;
  follow_ups_created?: number;
  followups_executed?: number;
  followups_queued?: number;
  experiments_completed?: number;
  zero_event_experiments?: number;
  failed_experiments?: number;
  recommendations_generated?: number;
  recommendations_deferred?: number;
  recommendations_proposed?: number;
  hypotheses_advanced_to_backtesting: number;
  strategies_backtested: number;
  passed_validation: number;
  promising: number;
  needs_more_research: number;
  rejected: number;
  duplicates_skipped: number;
  duplicate_rejected?: number;
  insufficient_evidence: number;
  invalid_hypotheses: number;
  dispositions?: Record<string, number>;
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

export interface PerformanceMetrics {
  total_return: number;
  cagr: number;
  sharpe: number;
  sortino: number;
  max_drawdown: number;
  win_rate: number;
  n_trades: number;
  average_trade_return: number;
  volatility: number;
  benchmark_return: number;
  excess_return: number;
  event_count?: number | null;
  unique_assets?: number | null;
  event_mean_excess_return?: number | null;
  event_median_excess_return?: number | null;
  event_excess_ci_low?: number | null;
  event_excess_ci_high?: number | null;
  independent_event_count?: number | null;
  independent_event_mean_excess?: number | null;
  statistical_inference_available?: boolean | null;
  signal_vs_strategy_flag?: string | null;
  in_sample_metrics?: Record<string, number> | null;
  out_of_sample_metrics?: Record<string, number> | null;
  final_holdout_metrics?: Record<string, number> | null;
  net_excess_return_5bps?: number | null;
  // Methodology v7: realistic per-trade costs (absent on older results = flat).
  cost_model?: "FLAT" | "REALISTIC" | null;
  mean_cost_bps_per_side?: number | null;
  flat_cost_bps_per_side?: number | null;
  flat_cost_event_mean_excess?: number | null;
  // Excess over the average stock of each trade's own sector (absent on older
  // results, and when the test does not cover the sector).
  sector_comparison?: {
    mean_excess: number;
    market_mean_excess: number;
    event_count: number;
    coverage: number;
    pvalue?: number;
    ci_low?: number;
    ci_high?: number;
  } | null;
}

export interface EquityPoint {
  date: string;
  equity: number;
  benchmark_equity: number;
}

export interface MarketBarPoint {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface MarketBarSeries {
  symbol: string;
  bars: MarketBarPoint[];
}

export interface TradeRecord {
  symbol: string;
  entry_date: string;
  exit_date: string;
  side: "LONG" | "SHORT";
  entry_price: number;
  exit_price: number;
  return_pct: number;
  cost_bps: number;
}

export interface BacktestResult {
  result_id: string;
  plan_id: string;
  hypothesis_id: string;
  config_snapshot: Record<string, unknown>;
  metrics: PerformanceMetrics;
  trades: TradeRecord[];
  equity_curve: EquityPoint[];
}

export interface EvaluationResult {
  evaluation_id: string;
  hypothesis_id: string;
  validation_score: number;
  status: EvaluationStatus;
  strengths: string[];
  weaknesses: string[];
  risk_flags: string[];
  recommended_next_steps: string[];
  evidence_gates?: Array<{
    name: string;
    state: "PASS" | "PARTIAL" | "FAIL" | "NOT_TESTED";
    detail?: string;
    metrics?: Record<string, number>;
  }>;
  classification_why?: string | null;
  unresolved_question?: string | null;
  evidence_gate_target?: string | null;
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
  research_question?: string | null;
  classification_rationale?: string | null;
  strengths?: string[] | null;
  weaknesses?: string[] | null;
  risk_flags?: string[] | null;
  recommended_next_steps?: string[] | null;
  validation_score?: number | null;
  metrics?: PerformanceMetrics | null;
  plan_snapshot?: Record<string, unknown> | null;
}

export interface ResearchOpportunity {
  opportunity_id: string;
  symbol: string;
  as_of: string | null;
  opportunity_score: number;
  priority: OpportunityPriority;
  anomaly_ids: string[];
  signal_highlights: string[];
  supporting_metrics: Record<string, number>;
  summary: string;
  source_anomaly_types: AnomalyType[];
}

export type OpportunityResearchStatus =
  | "NOT_INVESTIGATED"
  | "RESEARCHING"
  | "HYPOTHESIS_REJECTED"
  | "INSUFFICIENT_EVIDENCE"
  | "NEEDS_MORE_RESEARCH"
  | "PROMISING"
  | "MULTIPLE_RESULTS";

export type RecommendationStatus =
  | "PROPOSED"
  | "APPROVED"
  | "QUEUED"
  | "COMPLETED"
  | "DISMISSED"
  | "DEFERRED";

export type QueueItemStatus =
  | "QUEUED"
  | "RUNNING"
  | "COMPLETED"
  | "FAILED"
  | "DEFERRED"
  | "CANCELLED";

export type ResearchThreadStatus = "ACTIVE" | "EXHAUSTED" | "PROMISING" | "CLOSED";

export interface MarketObservation {
  opportunity_id: string;
  symbol: string;
  statement: string;
  research_opportunity_score: number;
  supporting_metrics: Record<string, number>;
  signal_highlights: string[];
}

export interface BriefOpportunity {
  opportunity: ResearchOpportunity;
  research_status: OpportunityResearchStatus;
  hypotheses_generated: number;
  why_interesting: string;
}

export interface ResearchLearning {
  symbol: string | null;
  hypothesis_title: string;
  classification: EvaluationStatus | null;
  statement: string;
  grounded_metrics: Record<string, number>;
}

export interface RecommendedResearch {
  recommendation_id: string;
  research_run_id: string;
  source_hypothesis_id: string | null;
  source_opportunity_id: string | null;
  evaluation_id?: string | null;
  title: string;
  research_question: string;
  rationale: string;
  proposed_change: string;
  priority: OpportunityPriority;
  status: RecommendationStatus;
  grounded_metrics: Record<string, number>;
  source_classification: EvaluationStatus | null;
  selection_decision?: string | null;
  selection_reason?: string | null;
  research_thread_id?: string | null;
  child_hypothesis_id?: string | null;
  deferred_reason?: string | null;
}

export interface ResearchQueueItem {
  queue_item_id: string;
  recommendation_id: string;
  source_research_run_id: string;
  executing_research_run_id?: string | null;
  source_opportunity_id?: string | null;
  parent_hypothesis_id?: string | null;
  root_hypothesis_id?: string | null;
  research_thread_id?: string | null;
  research_generation: number;
  priority: OpportunityPriority;
  status: QueueItemStatus;
  selection_reason: string;
  queued_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  child_hypothesis_id?: string | null;
  error?: string | null;
}

export interface ResearchThread {
  research_thread_id: string;
  root_hypothesis_id: string;
  source_opportunity_id?: string | null;
  source_research_run_id?: string | null;
  symbol?: string | null;
  title: string;
  research_opportunity_score?: number | null;
  status: ResearchThreadStatus;
  current_generation: number;
  experiment_count: number;
  latest_classification?: EvaluationStatus | string | null;
  latest_learning?: string | null;
  next_queued_title?: string | null;
  created_at?: string | null;
  latest_activity_at?: string | null;
}

export interface LearningLoopStep {
  kind: "opportunity" | "hypothesis" | "outcome" | "learning" | "recommendation";
  title: string;
  detail?: string;
  metrics?: Record<string, number>;
}

export interface ResearchLearningLoop {
  opportunity_id: string;
  symbol: string;
  research_opportunity_score: number;
  steps: LearningLoopStep[];
}

export interface WhatHappensNext {
  proposed_count: number;
  queued_count: number;
  awaiting_results_count: number;
  deferred_count?: number;
  highest_priority_title: string | null;
  summary: string;
}

export interface AutonomousResearchSummary {
  new_assets_scanned: number;
  new_opportunities: number;
  new_hypotheses: number;
  new_experiments_completed: number;
  followups_created?: number;
  followups_queued?: number;
  followups_executed?: number;
  followups_considered: number;
  followups_completed: number;
  followups_deferred: number;
  followups_failed: number;
  recommendations_generated?: number;
  recommendations_deferred?: number;
  recommendations_proposed?: number;
  summary: string;
}

export interface ResearchBrief {
  research_run_id: string;
  state: ResearchRunState;
  headline: string;
  counts: ResearchRunCounts;
  promising_hypothesis_ids: string[];
  reports: ResearchReport[];
  executive_summary?: string;
  what_the_ai_found?: string[];
  market_observations?: MarketObservation[];
  what_the_ai_learned?: ResearchLearning[];
  duplicate_research_note?: string | null;
  research_outcomes?: Record<string, unknown[]>;
  recommended_next_research?: string[];
  recommendations?: RecommendedResearch[];
  brief_opportunities?: BriefOpportunity[];
  learning_loops?: ResearchLearningLoop[];
  what_happens_next?: WhatHappensNext | null;
  autonomous_research?: AutonomousResearchSummary | null;
  opportunities?: ResearchOpportunity[];
  funnel?: ResearchRunCounts | null;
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

export interface OpportunityListResponse {
  research_run_id: string;
  opportunities: ResearchOpportunity[];
}

export interface MarketAnomaly {
  anomaly_id: string;
  symbol: string;
  anomaly_type: AnomalyType;
  severity: number;
  description: string;
  supporting_metrics: Record<string, number>;
  as_of: string | null;
  /** Computed 0–100; fall back to Math.round(severity * 100) if absent. */
  signal_strength?: number;
}

export interface SignalCondition {
  feature: string;
  operator: string;
  value: number;
  value_high: number | null;
}

export interface EntryRules {
  conditions: SignalCondition[];
  logic: "AND" | "OR";
  side: "LONG" | "SHORT";
}

export interface ExitRules {
  holding_period_days: number;
  stop_loss_pct: number | null;
  take_profit_pct: number | null;
  conditions: SignalCondition[];
  logic: "AND" | "OR";
}

export interface WalkForwardConfig {
  enabled: boolean;
  train_days: number;
  test_days: number;
  step_days: number;
}

export interface ResearchPlan {
  plan_id: string;
  hypothesis_id: string;
  asset_universe: string[];
  required_features: string[];
  entry_rules: EntryRules;
  exit_rules: ExitRules;
  holding_period: number;
  backtest_start: string;
  backtest_end: string;
  benchmark: string;
  transaction_cost_bps: number;
  cost_model?: "FLAT" | "REALISTIC";
  walk_forward: WalkForwardConfig;
  evaluation_metrics: string[];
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
  source_opportunity_id?: string | null;
  research_question?: string | null;
  research_type?: string | null;
  research_generation?: number | null;
  parent_hypothesis_id?: string | null;
  memory_metadata?: Record<string, unknown> | null;
  lineage?: Record<string, unknown> | null;
  experiment_spec?: Record<string, unknown> | null;
}

export interface PipelineStageEvent {
  stage: string;
  status: string;
  agent_name: string;
  timestamp: string | null;
  summary: string;
  reason?: string | null;
}

export interface HypothesisArtifact {
  hypothesis: Hypothesis;
  pipeline_outcome: HypothesisPipelineOutcome | null;
  pipeline_reason: string | null;
  pipeline_stages: PipelineStageEvent[];
  opportunity?: ResearchOpportunity | null;
  anomalies: MarketAnomaly[];
  plan?: ResearchPlan | null;
  backtest_result?: BacktestResult | null;
  evaluation?: EvaluationResult | null;
  report_id?: string | null;
}

export interface HypothesisArtifactListResponse {
  research_run_id: string;
  artifacts: HypothesisArtifact[];
}

export interface HumanReviewResponse {
  hypothesis_id: string;
  action: HumanReviewAction;
  status: EvaluationStatus | null;
  message: string;
}

export interface SchedulerStatus {
  enabled: boolean;
  timezone: string;
  configured_run_time: string;
  next_run: string | null;
  last_run_id: string | null;
  last_run_status: string | null;
  last_run_time: string | null;
  last_skip_reason: string | null;
  is_trading_day_today: boolean;
  local_date_today: string;
}

export interface ResearchExportResponse {
  export_id: string;
  research_run_id: string;
  file_name: string;
  file_path: string;
  status: string;
  error: string | null;
}

/** One backtested experiment in the history view (GET /experiments). */
export interface ExperimentHistoryRow {
  hypothesis_id: string;
  research_run_id: string;
  run_trigger: string | null;
  preregistration: string | null;
  created_at: string | null;
  title: string;
  idea_key: string;
  status: string;
  human_review: string | null;
  research_type: "NEW" | "FOLLOW_UP" | "PREREGISTERED" | "RETEST";
  retest_of: string | null;
  retested_by: string[];
  side: "LONG" | "SHORT";
  hypothesis_type: string | null;
  holding_period: number | null;
  universe_size: number;
  methodology_version: number;
  is_current_methodology: boolean;
  hedge_method: string | null;
  event_count: number | null;
  independent_event_count: number | null;
  mean_excess: number | null;
  pvalue: number | null;
  in_sample_mean_excess: number | null;
  oos_mean_excess: number | null;
  portfolio_excess: number | null;
  deflated_sharpe: number | null;
  bh_adjusted_p: number | null;
  holdout_status: "EVALUATED" | "UNTOUCHED" | "NONE";
  holdout_mean_excess: number | null;
  validation_score: number | null;
  gates: { name: string; state: string }[];
  risk_flags: string[];
}

export interface ExperimentHistoryResponse {
  current_methodology_version: number;
  summary: {
    experiments: number;
    ideas: number;
    by_status: Record<string, number>;
    by_methodology_version: Record<string, number>;
    by_research_type: Record<string, number>;
    stale: number;
    holdouts_evaluated: number;
  };
  experiments: ExperimentHistoryRow[];
}

export interface OverviewCandidate extends ExperimentHistoryRow {
  consistent: boolean | null;
  best_year: number | null;
  mean_without_best_year: number | null;
  best_year_share: number | null;
  survives_without_best_year: boolean | null;
  meets_bar: boolean;
}

export interface Preregistration {
  name: string;
  title: string;
  written: string;
  decision: string | null;
  document: string;
}

export interface AutopilotOverview {
  enabled: boolean;
  scheduler_enabled: boolean;
  next_run: string | null;
  retests_per_night: number;
  failure_streak: number;
  max_consecutive_failures: number;
  circuit_breaker_open: boolean;
  last_scheduled_run: {
    research_run_id: string;
    state: string;
    started_at: string | null;
    error: string | null;
  } | null;
  latest_digest: { name: string; modified_at: string; markdown: string } | null;
}

export interface Overview {
  current_methodology_version: number;
  evidence: {
    experiments: number;
    ideas: number;
    current_methodology: number;
    stale: number;
    with_pvalue: number;
    distinct_trials: number;
    distinct_rules: number;
    broad_universe: number;
    holdouts_evaluated: number;
    by_status: Record<string, number>;
  };
  candidates: OverviewCandidate[];
  candidate_rule: string;
  preregistrations: Preregistration[];
  forward: ForwardTracking;
  autopilot: AutopilotOverview;
}

export interface ForwardSignal {
  symbol: string;
  signal_date: string;
  status: "OPEN" | "CLOSED" | "WITHDRAWN";
  entry_date: string | null;
  exit_date: string | null;
  excess_return: number | null;
}

export interface ForwardRule {
  name: string;
  title: string;
  document: string | null;
  side: "LONG" | "SHORT";
  holding_period: number;
  tracking_start: string;
  verdict_date: string;
  days_to_verdict: number;
  verdict_rule: string;
  verdict: "TRACKING" | "PASSED" | "FAILED" | "INCONCLUSIVE";
  spec_edited: boolean;
  signals: number;
  open: number;
  closed: number;
  withdrawn: number;
  recorded_live: number;
  scored: number;
  independent_events: number;
  min_independent_events: number;
  windows: number;
  min_windows: number;
  mean_excess: number | null;
  all_events_mean_excess: number | null;
  hit_rate: number | null;
  pvalue: number | null;
  ci_low: number | null;
  ci_high: number | null;
  last_signal_date: string | null;
  recent: ForwardSignal[];
}

export interface ForwardTracking {
  rules: ForwardRule[];
  error: string | null;
}

/** One call from the append-only paper ledger. */
export interface PaperCall {
  rule: string;
  rule_title: string;
  symbol: string;
  side: "LONG" | "SHORT";
  status: "OPEN" | "CLOSED" | "WITHDRAWN";
  /** Exported before its entry date. */
  live: boolean;
  signal_date: string;
  exported_at: string;
  entry_date: string;
  entry_price: number | null;
  exit_date: string | null;
  exit_price: number | null;
  net_return: number | null;
  excess_return: number | null;
  withdrawn_at: string | null;
  in_book: boolean;
  not_in_book_because: string | null;
  book_return: number | null;
  book_exit_date: string | null;
}

export interface PaperPoint {
  date: string;
  value: number;
  daily_return: number;
  drawdown: number;
  invested: number;
  spy: number;
  control: number;
}

export interface PaperStats {
  value: number;
  total_return: number;
  max_drawdown: number;
}

export interface PaperRecord {
  closed: number;
  wins: number;
  losses: number;
  mean_net_return: number | null;
  best: number | null;
  worst: number | null;
}

export interface PaperScorecard {
  generated_at: string;
  disclaimer: string;
  error: string | null;
  ledger: {
    ok: boolean;
    entries: number;
    head: string | null;
    problems: string[];
    live_calls: number;
    backfilled_calls: number;
    not_exported: number;
  };
  rules: (Omit<ForwardRule, "recent"> & { spec_removed: boolean })[];
  portfolio: {
    rules: {
      starting_capital: number;
      max_positions: number;
      idle_cash_rate: number;
      control_seed: number;
    };
    start: string | null;
    as_of: string | null;
    series: PaperPoint[];
    book: PaperStats & { trades: number; open_positions: number; average_invested: number };
    spy: PaperStats;
    control: PaperStats & { trades: number };
    not_traded: Record<string, number>;
  } | null;
  record: PaperRecord;
  backfilled_record: PaperRecord;
  open_calls: PaperCall[];
  closed_calls: PaperCall[];
  withdrawn_calls: PaperCall[];
}
