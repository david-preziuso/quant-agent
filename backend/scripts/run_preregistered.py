"""Run a pre-registered batch of experiments through the real pipeline agents.

Each experiment is planned, backtested, graded by the critic and persisted
under one research run, so it is recorded in the multiple-testing ledger,
Research Memory and the run's CSV/PDF export exactly like any other test.

Research Memory's duplicate check is deliberately skipped: a pre-registered
replication runs the same rule on different universes on purpose.

Usage:
    python scripts/run_preregistered.py ../docs/preregistration/<spec>.yaml
"""

from __future__ import annotations

import asyncio
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.backtesting.agent import BacktestingAgent  # noqa: E402
from app.agents.critic.agent import EvaluationCriticAgent  # noqa: E402
from app.agents.memory.agent import ResearchMemoryAgent, embed_text  # noqa: E402
from app.agents.planning.agent import ResearchPlanningAgent, hypothesis_to_plan  # noqa: E402
from app.db.models import HypothesisRecord, ResearchRun  # noqa: E402
from app.db.session import AsyncSessionLocal  # noqa: E402
from app.schemas.agents import CriticRequest  # noqa: E402
from app.schemas.domain import (  # noqa: E402
    EntryRules,
    ExperimentMode,
    Hypothesis,
    HypothesisType,
    ResearchRunState,
    ResearchTrigger,
    SignalCondition,
    ValidationStage,
)
from app.services.universe import get_sector_map  # noqa: E402


def _universe(exp: dict, sectors: dict[str, str], end: date) -> list[str]:
    if exp.get("index") == "sp500":
        # Current members; the backtester adds former members (point-in-time).
        from app.services.universe import get_membership

        membership = get_membership()
        return sorted(t for t in membership.intervals if membership.is_member(t, end))
    if exp.get("sectors"):
        keep = set(exp["sectors"])
        return sorted(t for t, s in sectors.items() if s in keep)
    if exp.get("exclude_sectors"):
        drop = set(exp["exclude_sectors"])
        return sorted(t for t, s in sectors.items() if s not in drop)
    if exp.get("symbols"):
        return [str(s).upper() for s in exp["symbols"]]
    raise SystemExit(f"experiment {exp.get('label')!r} has no universe")


async def main(spec_path: Path) -> None:
    spec = yaml.safe_load(spec_path.read_text())
    hyp = spec["hypothesis"]
    sectors = get_sector_map()
    conditions = [SignalCondition.model_validate(c) for c in hyp["conditions"]]
    start = date.fromisoformat(str(spec["backtest_start"]))
    end = date.fromisoformat(str(spec["backtest_end"]))

    async with AsyncSessionLocal() as session:
        run = ResearchRun(
            trigger=ResearchTrigger.MANUAL.value,
            state=ResearchRunState.BACKTESTING.value,
            metadata_={"preregistration": spec["name"], "document": spec.get("document")},
            counts={},
            ranked_finding_ids=[],
            started_at=datetime.now(timezone.utc),
        )
        session.add(run)
        await session.commit()
        print(f"research run {run.id}")

        rows = []
        for exp in spec["experiments"]:
            exp_start = date.fromisoformat(str(exp.get("backtest_start", start)))
            exp_end = date.fromisoformat(str(exp.get("backtest_end", end)))
            stage = exp.get("validation_stage")
            universe = _universe(exp, sectors, exp_end)
            h = Hypothesis(
                title=f"{hyp['title']} — {exp['label']}",
                hypothesis_statement=f"{hyp['statement']} Universe: {exp['label']}.",
                rationale=f"Pre-registered replication ({spec['name']}).",
                hypothesis_type=HypothesisType(hyp["type"]),
                asset_universe=universe,
                signal_conditions=conditions,
                expected_behavior="Positive mean excess return vs benchmark (pre-registered).",
                holding_period=int(hyp["holding_period"]),
                benchmark=hyp.get("benchmark", "SPY"),
                side=hyp.get("side", "LONG"),
                confidence=0.5,
                research_question=f"Does the rule replicate in: {exp['label']}?",
            )
            session.add(
                HypothesisRecord(
                    id=h.hypothesis_id,
                    research_run_id=run.id,
                    title=h.title,
                    status="GENERATED",
                    confidence=h.confidence,
                    payload={**h.model_dump(mode="json"), "research_type": "PREREGISTERED"},
                    pipeline_outcome="ADVANCED_TO_BACKTESTING",
                    root_hypothesis_id=h.hypothesis_id,
                    research_generation=0,
                )
            )
            window: dict = {}
            if stage == "FINAL_HOLDOUT":
                # The whole window IS the holdout: no further split, no cut.
                window = {
                    "validation_stage": ValidationStage.FINAL_HOLDOUT,
                    "in_sample_end": exp_end,
                    "out_of_sample_start": None,
                    "period_exposure": {
                        "finalHoldoutStart": exp_start.isoformat(),
                        "finalHoldoutEnd": exp_end.isoformat(),
                    },
                }
            plan = hypothesis_to_plan(h, as_of=exp_end).model_copy(
                update={
                    **window,
                    "backtest_start": exp_start,
                    "backtest_end": exp_end,
                    "experiment_mode": ExperimentMode.EVENT_STUDY,
                    "transaction_cost_bps": float(hyp.get("transaction_cost_bps", 5.0)),
                    "entry_rules": EntryRules(
                        conditions=conditions, logic="AND", side=hyp.get("side", "LONG")
                    ),
                }
            )
            await ResearchPlanningAgent()._persist(session, plan)
            result = await BacktestingAgent().run(
                session, plan, research_run_id=run.id, persist=True
            )
            evaluation = await EvaluationCriticAgent().run(
                session,
                CriticRequest(hypothesis=h, plan=plan, result=result),
                research_run_id=run.id,
                persist=True,
            )
            rec = await session.get(HypothesisRecord, h.hypothesis_id)
            rec.status = evaluation.status.value
            rec.pipeline_outcome = evaluation.status.value
            rec.pipeline_reason = f"Pre-registered experiment ({spec['name']})."
            vec, model = embed_text(h.hypothesis_statement)
            await ResearchMemoryAgent()._persist_embedding(session, h.hypothesis_id, vec, model)
            await session.commit()

            m = result.metrics
            pit = m.point_in_time_universe or {}
            row = {
                "label": exp["label"],
                "tickers": len(universe),
                "events": m.event_count,
                "independent": m.independent_event_count,
                "mean_excess": m.event_mean_excess_return,
                "ci": (m.event_excess_ci_low, m.event_excess_ci_high),
                "p": m.independent_event_excess_pvalue,
                "oos_mean": (m.out_of_sample_metrics or {}).get("event_mean_excess_return"),
                "holdout_mean": (m.final_holdout_metrics or {}).get("event_mean_excess_return"),
                "portfolio_hedged_excess": m.excess_return,
                "hedged_sharpe": m.hedged_sharpe,
                "hedged_max_drawdown": m.hedged_max_drawdown,
                "mean_hedge_beta": m.mean_hedge_beta,
                "net_excess_5bps": m.net_excess_return_5bps,
                "coverage": pit.get("member_day_coverage"),
                "status": evaluation.status.value,
            }
            rows.append(row)
            print(row, flush=True)

        run.state = ResearchRunState.COMPLETED.value
        run.completed_at = datetime.now(timezone.utc)
        run.counts = {"hypotheses_generated": len(rows), "backtests_completed": len(rows)}
        await session.commit()

    print("\nlabel | events (indep) | mean excess | 95% CI | p | OOS mean | status")
    for r in rows:
        lo, hi = r["ci"]
        fmt = lambda x: "n/a" if x is None else f"{x:+.2%}"  # noqa: E731
        p = "n/a" if r["p"] is None else f"{r['p']:.3f}"
        print(
            f"{r['label']} | {r['events']} ({r['independent']}) | {fmt(r['mean_excess'])} | "
            f"{fmt(lo)}..{fmt(hi)} | {p} | {fmt(r['oos_mean'])} | {r['status']}"
        )


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]).resolve()))
