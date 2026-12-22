"""Shared domain enums and core research models."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, computed_field, model_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ResearchRunState(StrEnum):
    PENDING = "PENDING"
    MONITORING = "MONITORING"
    OPPORTUNITIES_DETECTED = "OPPORTUNITIES_DETECTED"
    HYPOTHESES_GENERATED = "HYPOTHESES_GENERATED"
    RESEARCH_PLANNED = "RESEARCH_PLANNED"
    BACKTESTING = "BACKTESTING"
    EVALUATING = "EVALUATING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REJECTED = "REJECTED"


# Run states that mean "still executing".
ACTIVE_RUN_STATES = frozenset(
    {
        ResearchRunState.PENDING.value,
        ResearchRunState.MONITORING.value,
        ResearchRunState.OPPORTUNITIES_DETECTED.value,
        ResearchRunState.HYPOTHESES_GENERATED.value,
        ResearchRunState.RESEARCH_PLANNED.value,
        ResearchRunState.BACKTESTING.value,
        ResearchRunState.EVALUATING.value,
        ResearchRunState.REPORTING.value,
    }
)
# A run still "active" after this long was abandoned (crash, killed process).
ACTIVE_RUN_STALE_AFTER = timedelta(hours=6)


class ResearchTrigger(StrEnum):
    SCHEDULED = "SCHEDULED"
    MANUAL = "MANUAL"


class AnomalyType(StrEnum):
    ABNORMAL_VOLUME = "ABNORMAL_VOLUME"  # backward compat
    UNUSUALLY_HIGH_VOLUME = "UNUSUALLY_HIGH_VOLUME"
    UNUSUALLY_LOW_VOLUME = "UNUSUALLY_LOW_VOLUME"
    MOMENTUM = "MOMENTUM"
    VOLATILITY_SPIKE = "VOLATILITY_SPIKE"
    LARGE_PRICE_MOVE = "LARGE_PRICE_MOVE"


class HypothesisPipelineOutcome(StrEnum):
    GENERATED = "GENERATED"
    ADVANCED_TO_BACKTESTING = "ADVANCED_TO_BACKTESTING"
    SKIPPED_DUPLICATE = "SKIPPED_DUPLICATE"
    FOLLOW_UP_CREATED = "FOLLOW_UP_CREATED"
    DUPLICATE_REJECTED = "DUPLICATE_REJECTED"
    REJECTED_BEFORE_BACKTESTING = "REJECTED_BEFORE_BACKTESTING"
    RESEARCH_PLANNING_FAILED = "RESEARCH_PLANNING_FAILED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    BACKTEST_FAILED = "BACKTEST_FAILED"
    INVALID_HYPOTHESIS = "INVALID_HYPOTHESIS"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    PROMISING = "PROMISING"
    NEEDS_MORE_RESEARCH = "NEEDS_MORE_RESEARCH"
    REJECTED = "REJECTED"


class HypothesisDisposition(StrEnum):
    """Terminal disposition for every generated hypothesis (traceability)."""

    BACKTESTED = "BACKTESTED"
    MEMORY_REUSED = "MEMORY_REUSED"
    FOLLOW_UP_CREATED = "FOLLOW_UP_CREATED"
    DUPLICATE_REJECTED = "DUPLICATE_REJECTED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    DEFERRED = "DEFERRED"
    FAILED = "FAILED"
    INVALID = "INVALID"
    PENDING = "PENDING"


class ExperimentMode(StrEnum):
    PORTFOLIO = "PORTFOLIO"
    EVENT_STUDY = "EVENT_STUDY"


class ValidationStage(StrEnum):
    DISCOVERY = "DISCOVERY"
    IN_SAMPLE = "IN_SAMPLE"
    OUT_OF_SAMPLE = "OUT_OF_SAMPLE"
    ROBUSTNESS = "ROBUSTNESS"
    FINAL = "FINAL"
    FINAL_HOLDOUT = "FINAL_HOLDOUT"


class LearningKind(StrEnum):
    EMPIRICAL = "EMPIRICAL"
    RESEARCH_MEMORY = "RESEARCH_MEMORY"


class MemoryAction(StrEnum):
    SKIP = "SKIP"
    MODIFY = "MODIFY"
    EXTEND = "EXTEND"
    PROCEED = "PROCEED"
    FOLLOW_UP = "FOLLOW_UP"
    DUPLICATE_REJECT = "DUPLICATE_REJECT"


class OpportunityPriority(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class HypothesisType(StrEnum):
    MOMENTUM = "MOMENTUM"
    MEAN_REVERSION = "MEAN_REVERSION"
    VOLUME_CONFIRMED_MOMENTUM = "VOLUME_CONFIRMED_MOMENTUM"


class EvaluationStatus(StrEnum):
    REJECTED = "REJECTED"
    NEEDS_MORE_RESEARCH = "NEEDS_MORE_RESEARCH"
    PROMISING = "PROMISING"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class AgentActivityStatus(StrEnum):
    STARTED = "STARTED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    RETRYING = "RETRYING"
    SKIPPED = "SKIPPED"


class HumanReviewAction(StrEnum):
    APPROVE = "APPROVE"
    DISMISS = "DISMISS"
    REQUEST_MORE_RESEARCH = "REQUEST_MORE_RESEARCH"


class RecommendationStatus(StrEnum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    QUEUED = "QUEUED"
    COMPLETED = "COMPLETED"
    DISMISSED = "DISMISSED"
    DEFERRED = "DEFERRED"


class QueueItemStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    DEFERRED = "DEFERRED"
    CANCELLED = "CANCELLED"


class ResearchThreadStatus(StrEnum):
    ACTIVE = "ACTIVE"
    EXHAUSTED = "EXHAUSTED"
    PROMISING = "PROMISING"
    CLOSED = "CLOSED"


class FollowUpDecision(StrEnum):
    QUEUED = "QUEUED"
    DEFERRED = "DEFERRED"
    DISMISSED = "DISMISSED"


class ResearchType(StrEnum):
    NEW = "NEW"
    FOLLOW_UP = "FOLLOW_UP"
    # Fixed by a pre-registration document; never re-tested automatically.
    PREREGISTERED = "PREREGISTERED"
    # Autopilot re-run of an older result under the current methodology.
    RETEST = "RETEST"


class OpportunityResearchStatus(StrEnum):
    NOT_INVESTIGATED = "NOT_INVESTIGATED"
    RESEARCHING = "RESEARCHING"
    HYPOTHESIS_REJECTED = "HYPOTHESIS_REJECTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    NEEDS_MORE_RESEARCH = "NEEDS_MORE_RESEARCH"
    PROMISING = "PROMISING"
    MULTIPLE_RESULTS = "MULTIPLE_RESULTS"


class ConditionOperator(StrEnum):
    GT = "GT"
    GTE = "GTE"
    LT = "LT"
    LTE = "LTE"
    EQ = "EQ"
    BETWEEN = "BETWEEN"


class FeatureName(StrEnum):
    VOLUME_ZSCORE_30D = "VOLUME_ZSCORE_30D"
    RETURN_1D = "RETURN_1D"
    RETURN_5D = "RETURN_5D"
    RETURN_10D = "RETURN_10D"
    RETURN_20D = "RETURN_20D"
    VOLATILITY_20D = "VOLATILITY_20D"
    SMA_20 = "SMA_20"
    SMA_50 = "SMA_50"
    PRICE_VS_SMA_20 = "PRICE_VS_SMA_20"
    ABS_RETURN_1D = "ABS_RETURN_1D"
    # Close relative to the highest close of the past 52 weeks (<= 0).
    DIST_52W_HIGH = "DIST_52W_HIGH"
    # Overnight gap: today's open vs yesterday's close.
    GAP_OPEN = "GAP_OPEN"
    # 20-day return minus the median 20-day return of same-sector index
    # members on that date (multi-stock tests only).
    SECTOR_REL_RETURN_20D = "SECTOR_REL_RETURN_20D"
    # 12-1 month momentum: return from 252 to 21 trading days ago (skips the
    # most recent month, which tends to reverse).
    MOMENTUM_12_1 = "MOMENTUM_12_1"


# ---------------------------------------------------------------------------
# Signal / plan building blocks (deterministic for backtester)
# ---------------------------------------------------------------------------


class SignalCondition(BaseModel):
    """A single testable condition — never free-form natural language."""

    feature: FeatureName
    operator: ConditionOperator
    value: float
    value_high: float | None = Field(
        default=None,
        description="Upper bound when operator is BETWEEN",
    )

    @model_validator(mode="after")
    def between_requires_high(self) -> SignalCondition:
        if self.operator == ConditionOperator.BETWEEN and self.value_high is None:
            raise ValueError("value_high is required when operator is BETWEEN")
        return self


class EntryRules(BaseModel):
    conditions: list[SignalCondition] = Field(min_length=1)
    logic: Literal["AND", "OR"] = "AND"
    side: Literal["LONG", "SHORT"] = "LONG"


class ExitRules(BaseModel):
    holding_period_days: int = Field(ge=1, le=252)
    stop_loss_pct: float | None = Field(default=None, ge=0, le=1)
    take_profit_pct: float | None = Field(default=None, ge=0, le=1)
    conditions: list[SignalCondition] = Field(default_factory=list)
    logic: Literal["AND", "OR"] = "OR"


class WalkForwardConfig(BaseModel):
    enabled: bool = False
    train_days: int = Field(default=252, ge=20)
    test_days: int = Field(default=63, ge=5)
    step_days: int = Field(default=21, ge=1)


# ---------------------------------------------------------------------------
# Domain entities
# ---------------------------------------------------------------------------


class MarketAnomaly(BaseModel):
    anomaly_id: UUID = Field(default_factory=uuid4)
    symbol: str
    anomaly_type: AnomalyType
    severity: float = Field(ge=0, le=1, description="0-1 confidence/severity")
    description: str
    supporting_metrics: dict[str, float] = Field(default_factory=dict)
    as_of: date | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def signal_strength(self) -> int:
        return max(0, min(100, round(self.severity * 100)))


class ResearchOpportunity(BaseModel):
    opportunity_id: UUID = Field(default_factory=uuid4)
    symbol: str
    as_of: date | None = None
    opportunity_score: int = Field(ge=0, le=100)
    priority: OpportunityPriority
    anomaly_ids: list[UUID] = Field(default_factory=list)
    signal_highlights: list[str] = Field(default_factory=list)
    supporting_metrics: dict[str, float] = Field(default_factory=dict)
    summary: str
    source_anomaly_types: list[AnomalyType] = Field(default_factory=list)
    # Explainability: component contributions to research priority (not expected return).
    score_components: dict[str, float] = Field(default_factory=dict)


class Hypothesis(BaseModel):
    hypothesis_id: UUID = Field(default_factory=uuid4)
    title: str
    hypothesis_statement: str
    rationale: str
    hypothesis_type: HypothesisType
    asset_universe: list[str] = Field(min_length=1)
    signal_conditions: list[SignalCondition] = Field(min_length=1)
    expected_behavior: str
    holding_period: int = Field(ge=1, le=252, description="Trading days")
    benchmark: str = "SPY"
    # SHORT: profit if the stock underperforms; graded as short stock / long SPY.
    side: Literal["LONG", "SHORT"] = "LONG"
    confidence: float = Field(ge=0, le=1)
    source_anomalies: list[UUID] = Field(default_factory=list)
    source_opportunity_id: UUID | None = None
    research_question: str | None = None
    parent_hypothesis_id: UUID | None = None
    root_hypothesis_id: UUID | None = None
    research_generation: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _ensure_lineage(self) -> Hypothesis:
        if self.root_hypothesis_id is None:
            self.root_hypothesis_id = self.hypothesis_id
        return self


class ResearchPlan(BaseModel):
    plan_id: UUID = Field(default_factory=uuid4)
    hypothesis_id: UUID
    asset_universe: list[str] = Field(min_length=1)
    required_features: list[FeatureName]
    entry_rules: EntryRules
    exit_rules: ExitRules
    holding_period: int = Field(ge=1, le=252)
    backtest_start: date
    backtest_end: date
    benchmark: str = "SPY"
    transaction_cost_bps: float = Field(default=5.0, ge=0)
    # REALISTIC: event studies charge modelled spread + impact per trade, with
    # transaction_cost_bps as the floor (see services/transaction_costs.py).
    cost_model: Literal["FLAT", "REALISTIC"] = "REALISTIC"
    walk_forward: WalkForwardConfig = Field(default_factory=WalkForwardConfig)
    experiment_mode: ExperimentMode = ExperimentMode.PORTFOLIO
    validation_stage: ValidationStage = ValidationStage.DISCOVERY
    # Chronological OOS split (inclusive discovery/in-sample ends at in_sample_end).
    in_sample_end: date | None = None
    out_of_sample_start: date | None = None
    # Discovery / validation / final-holdout exposure metadata (ISO date strings).
    period_exposure: dict[str, str] | None = None
    # Event-study forward horizons (trading days). Empty → holding_period only / defaults.
    horizons: list[int] = Field(default_factory=list)
    evaluation_metrics: list[str] = Field(
        default_factory=lambda: [
            "total_return",
            "cagr",
            "sharpe",
            "sortino",
            "max_drawdown",
            "win_rate",
            "n_trades",
            "excess_return",
            "event_mean_excess_return",
        ]
    )


class PerformanceMetrics(BaseModel):
    total_return: float
    cagr: float
    sharpe: float
    sortino: float
    max_drawdown: float
    win_rate: float
    n_trades: int
    average_trade_return: float
    volatility: float
    # Portfolio equity-curve buy-and-hold benchmark return (continuous holding).
    benchmark_return: float
    # Portfolio return in excess of the benchmark. With a hedged curve this is
    # the hedged portfolio's total return (each position offset by SPY over its
    # own holding days, 0 when flat); otherwise total_return - benchmark_return.
    excess_return: float
    # "hedged" or "total_minus_benchmark" (legacy, unhedged).
    excess_basis: str | None = None
    # "beta" (hedge sized by each stock's point-in-time beta) or "dollar".
    hedge_method: str | None = None
    mean_hedge_beta: float | None = None
    short_borrow_bps_per_year: float | None = None
    hedged_sharpe: float | None = None
    hedged_max_drawdown: float | None = None
    hedged_volatility: float | None = None
    # Event-matched (signal holding-period) aggregates — distinct from portfolio excess.
    event_count: int | None = None
    unique_assets: int | None = None
    event_mean_return: float | None = None
    event_median_return: float | None = None
    event_mean_excess_return: float | None = None
    event_median_excess_return: float | None = None
    event_return_std: float | None = None
    event_excess_ci_low: float | None = None
    event_excess_ci_high: float | None = None
    # Independence-aware event counts / CIs
    independent_event_count: int | None = None
    independent_event_mean_excess: float | None = None
    independent_event_excess_ci_low: float | None = None
    independent_event_excess_ci_high: float | None = None
    # False when independent sample is too small for bootstrap/inferential CI.
    statistical_inference_available: bool | None = None
    # Optional chronological split metrics
    in_sample_metrics: dict[str, float] | None = None
    out_of_sample_metrics: dict[str, float] | None = None
    final_holdout_metrics: dict[str, float] | None = None
    # Gross vs net (transaction costs)
    gross_return: float | None = None
    gross_excess_return: float | None = None
    gross_sharpe: float | None = None
    net_return_1bps: float | None = None
    net_excess_return_1bps: float | None = None
    net_sharpe_1bps: float | None = None
    net_return_5bps: float | None = None
    net_excess_return_5bps: float | None = None
    net_sharpe_5bps: float | None = None
    net_return_10bps: float | None = None
    net_excess_return_10bps: float | None = None
    net_sharpe_10bps: float | None = None
    estimated_transaction_cost_5bps: float | None = None
    # Signal vs strategy diagnostics
    signal_vs_strategy_flag: str | None = None
    # Evidence windows exposure (ISO dates as strings in nested dict)
    period_exposure: dict[str, str] | None = None
    # Primary holding period used for headline event metrics (other horizons
    # are reported separately in horizon_breakdown, not pooled).
    primary_horizon_days: int | None = None
    horizon_breakdown: dict[str, dict[str, float]] | None = None
    # Robustness: per-year windows and market-regime breakdown.
    rolling_windows: list[dict[str, Any]] | None = None
    regime_breakdown: dict[str, dict[str, float]] | None = None
    robustness_summary: dict[str, float] | None = None
    # Multiple-testing inputs.
    independent_event_excess_pvalue: float | None = None
    sharpe_per_period: float | None = None
    sharpe_basis: str | None = None
    returns_skew: float | None = None
    returns_kurtosis: float | None = None
    n_return_periods: int | None = None
    # Persisted trades are capped; metrics always cover all trades.
    total_trade_count: int | None = None
    stored_trade_count: int | None = None
    sector_breakdown: dict[str, dict[str, float]] | None = None
    # Excess over the average stock of each trade's own sector, next to the
    # same trades' excess over SPY (see services/sector_comparison.py).
    sector_comparison: dict[str, float] | None = None
    universe_survivorship_biased: bool | None = None
    # Point-in-time universe summary: members/former members in window, how many
    # have price data, and the share of member-days covered.
    point_in_time_universe: dict[str, float] | None = None
    # See app/services/methodology.py; unstamped results are version 1.
    methodology_version: int | None = None
    model_config = {"extra": "allow"}

    @property
    def idea_max_drawdown(self) -> float:
        """Drawdown of the idea itself: hedged against the benchmark when available."""
        return self.hedged_max_drawdown if self.hedged_max_drawdown is not None else self.max_drawdown

    @property
    def idea_sharpe(self) -> float:
        """Sharpe of the idea itself: hedged against the benchmark when available."""
        return self.hedged_sharpe if self.hedged_sharpe is not None else self.sharpe


class TradeRecord(BaseModel):
    symbol: str
    entry_date: date
    exit_date: date
    side: Literal["LONG", "SHORT"]
    entry_price: float
    exit_price: float
    return_pct: float
    cost_bps: float
    # Event-study / event-matched benchmark fields (optional; portfolio mode may omit).
    signal_date: date | None = None
    horizon_days: int | None = None
    signal_inputs: dict[str, float] = Field(default_factory=dict)
    benchmark_return_pct: float | None = None
    excess_return_pct: float | None = None
    outcome: Literal["WIN", "LOSS", "FLAT"] | None = None
    # Benchmark units hedged per unit of position (point-in-time beta at the
    # signal); None = 1.0 (dollar-for-dollar).
    hedge_beta: float | None = None


class EquityPoint(BaseModel):
    date: date
    equity: float
    benchmark_equity: float
    # Same portfolio with each position offset by an equal and opposite
    # benchmark position; None for curves built without a benchmark.
    hedged_equity: float | None = None


class BacktestResult(BaseModel):
    result_id: UUID = Field(default_factory=uuid4)
    plan_id: UUID
    hypothesis_id: UUID
    config_snapshot: dict[str, Any]
    metrics: PerformanceMetrics
    trades: list[TradeRecord] = Field(default_factory=list)
    equity_curve: list[EquityPoint] = Field(default_factory=list)


class EvaluationResult(BaseModel):
    evaluation_id: UUID = Field(default_factory=uuid4)
    hypothesis_id: UUID
    validation_score: int = Field(ge=0, le=100)
    status: EvaluationStatus
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    # Explainable evidence gates (deterministic)
    evidence_gates: list[dict[str, Any]] = Field(default_factory=list)
    classification_why: str | None = None
    unresolved_question: str | None = None
    evidence_gate_target: str | None = None


class ResearchReport(BaseModel):
    report_id: UUID = Field(default_factory=uuid4)
    hypothesis_id: UUID
    research_run_id: UUID
    status: EvaluationStatus
    title: str
    why_investigated: str
    triggering_anomaly_summary: str
    experiment_design: str
    backtest_summary: str
    benchmark_comparison: str
    critic_evaluation: str
    risks_and_limitations: str
    final_assessment: str
    # Optional structured fields (nullable for backward compat)
    research_question: str | None = None
    classification_rationale: str | None = None
    strengths: list[str] | None = None
    weaknesses: list[str] | None = None
    risk_flags: list[str] | None = None
    recommended_next_steps: list[str] | None = None
    validation_score: int | None = None
    metrics: PerformanceMetrics | None = None
    plan_snapshot: dict[str, Any] | None = None


class AgentActivityEvent(BaseModel):
    activity_id: UUID = Field(default_factory=uuid4)
    research_run_id: UUID
    agent_name: str
    status: AgentActivityStatus
    started_at: datetime
    completed_at: datetime | None = None
    input_summary: dict[str, Any] = Field(default_factory=dict)
    output_summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    retry_count: int = 0
    decision: str | None = None


class ResearchRunCounts(BaseModel):
    assets_analyzed: int = 0
    anomalies_detected: int = 0
    opportunities_identified: int = 0
    hypotheses_generated: int = 0
    novel_hypotheses: int = 0
    memory_matches: int = 0
    followups_generated: int = 0
    hypotheses_advanced_to_backtesting: int = 0
    strategies_backtested: int = 0
    passed_validation: int = 0
    promising: int = 0
    needs_more_research: int = 0
    rejected: int = 0
    duplicates_skipped: int = 0
    duplicate_rejected: int = 0
    follow_ups_created: int = 0
    followups_executed: int = 0
    followups_queued: int = 0
    experiments_completed: int = 0
    zero_event_experiments: int = 0
    failed_experiments: int = 0
    insufficient_evidence: int = 0
    invalid_hypotheses: int = 0
    recommendations_generated: int = 0
    recommendations_deferred: int = 0
    recommendations_proposed: int = 0
    dispositions: dict[str, int] = Field(default_factory=dict)


class PipelineStageEvent(BaseModel):
    stage: str
    status: str
    agent_name: str
    timestamp: datetime | None = None
    summary: str = ""
    reason: str | None = None


class HypothesisArtifact(BaseModel):
    hypothesis: Hypothesis
    pipeline_outcome: HypothesisPipelineOutcome | None = None
    pipeline_reason: str | None = None
    pipeline_stages: list[PipelineStageEvent] = Field(default_factory=list)
    opportunity: ResearchOpportunity | None = None
    anomalies: list[MarketAnomaly] = Field(default_factory=list)
    plan: ResearchPlan | None = None
    backtest_result: BacktestResult | None = None
    evaluation: EvaluationResult | None = None
    report_id: UUID | None = None


class ResearchRunSummary(BaseModel):
    research_run_id: UUID
    trigger: ResearchTrigger
    state: ResearchRunState
    counts: ResearchRunCounts = Field(default_factory=ResearchRunCounts)
    ranked_finding_ids: list[UUID] = Field(default_factory=list)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error: str | None = None


class RecommendedResearch(BaseModel):
    """Structured follow-up experiment proposed after critique."""

    recommendation_id: UUID = Field(default_factory=uuid4)
    research_run_id: UUID
    source_hypothesis_id: UUID | None = None
    source_opportunity_id: UUID | None = None
    evaluation_id: UUID | None = None
    title: str
    research_question: str
    rationale: str
    proposed_change: str
    priority: OpportunityPriority = OpportunityPriority.MEDIUM
    status: RecommendationStatus = RecommendationStatus.PROPOSED
    grounded_metrics: dict[str, float] = Field(default_factory=dict)
    source_classification: EvaluationStatus | None = None
    selection_decision: FollowUpDecision | None = None
    selection_reason: str | None = None
    research_thread_id: UUID | None = None
    child_hypothesis_id: UUID | None = None
    deferred_reason: str | None = None
    # Structured executable experiment design (not prose-only).
    experiment_spec: dict[str, Any] = Field(default_factory=dict)


class ResearchQueueItem(BaseModel):
    queue_item_id: UUID = Field(default_factory=uuid4)
    recommendation_id: UUID
    source_research_run_id: UUID
    executing_research_run_id: UUID | None = None
    source_opportunity_id: UUID | None = None
    parent_hypothesis_id: UUID | None = None
    root_hypothesis_id: UUID | None = None
    research_thread_id: UUID | None = None
    research_generation: int = 0
    priority: OpportunityPriority = OpportunityPriority.MEDIUM
    status: QueueItemStatus = QueueItemStatus.QUEUED
    selection_reason: str = ""
    queued_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    child_hypothesis_id: UUID | None = None
    error: str | None = None


class ResearchThread(BaseModel):
    research_thread_id: UUID = Field(default_factory=uuid4)
    root_hypothesis_id: UUID
    source_opportunity_id: UUID | None = None
    source_research_run_id: UUID | None = None
    symbol: str | None = None
    title: str = ""
    research_opportunity_score: int | None = None
    status: ResearchThreadStatus = ResearchThreadStatus.ACTIVE
    current_generation: int = 0
    experiment_count: int = 0
    latest_classification: EvaluationStatus | None = None
    latest_learning: str | None = None
    next_queued_title: str | None = None
    created_at: datetime | None = None
    latest_activity_at: datetime | None = None


class FollowUpSelectionResult(BaseModel):
    decision: FollowUpDecision
    reason: str
    priority: OpportunityPriority = OpportunityPriority.MEDIUM


class MarketObservation(BaseModel):
    """Deterministic synthesis of notable market behavior for one opportunity."""

    opportunity_id: UUID
    symbol: str
    statement: str
    research_opportunity_score: int = Field(ge=0, le=100)
    supporting_metrics: dict[str, float] = Field(default_factory=dict)
    signal_highlights: list[str] = Field(default_factory=list)


class BriefOpportunity(BaseModel):
    """Research opportunity enriched for the daily brief."""

    opportunity: ResearchOpportunity
    research_status: OpportunityResearchStatus = OpportunityResearchStatus.NOT_INVESTIGATED
    hypotheses_generated: int = 0
    why_interesting: str = ""


class ResearchLearning(BaseModel):
    """Synthesized conclusion from a completed experiment (no pipeline IDs)."""

    symbol: str | None = None
    hypothesis_title: str
    classification: EvaluationStatus | None = None
    statement: str
    grounded_metrics: dict[str, float] = Field(default_factory=dict)
    learning_kind: LearningKind = LearningKind.EMPIRICAL


class LearningLoopStep(BaseModel):
    kind: Literal[
        "opportunity",
        "hypothesis",
        "outcome",
        "learning",
        "recommendation",
    ]
    title: str
    detail: str = ""
    metrics: dict[str, float] = Field(default_factory=dict)


class ResearchLearningLoop(BaseModel):
    opportunity_id: UUID
    symbol: str
    research_opportunity_score: int
    steps: list[LearningLoopStep] = Field(default_factory=list)


class WhatHappensNext(BaseModel):
    proposed_count: int = 0
    queued_count: int = 0
    awaiting_results_count: int = 0
    deferred_count: int = 0
    highest_priority_title: str | None = None
    summary: str = ""


class AutonomousResearchSummary(BaseModel):
    """Brief split between new market research and follow-up research."""

    new_assets_scanned: int = 0
    new_opportunities: int = 0
    new_hypotheses: int = 0
    new_experiments_completed: int = 0
    followups_created: int = 0
    followups_queued: int = 0
    followups_executed: int = 0
    followups_considered: int = 0
    followups_completed: int = 0
    followups_deferred: int = 0
    followups_failed: int = 0
    recommendations_generated: int = 0
    recommendations_deferred: int = 0
    recommendations_proposed: int = 0
    summary: str = ""
