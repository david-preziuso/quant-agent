"""Failed nights are reported, and a late failure keeps earlier work.

Regression tests for Dec 15–18: one run lost all five finished backtests when
its database connection dropped at the critic step, and the three nights
after failed at startup (database down) with nothing but a traceback in
launchd.err.log, so nobody noticed for a week.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.orchestration import nodes
from app.config import get_settings
from app.db.models import AgentActivity, Base, HypothesisRecord, ResearchRun
from app.schemas.agents import CreateResearchRunRequest
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.services import alerts, autopilot
from app.services import research_runs as svc
from tests.test_orchestration import _synthetic_download, db_session  # noqa: F401

DB_GONE = OperationalError(
    "SELECT 1", None, Exception("connection was closed in the middle of operation")
)


def _refused() -> OSError:
    try:
        try:
            raise ConnectionRefusedError(61, "Connect call failed ('127.0.0.1', 5434)")
        except ConnectionRefusedError as inner:
            raise OSError("Multiple exceptions: [Errno 61] Connect call failed") from inner
    except OSError as exc:
        return exc


# --- telling the user ------------------------------------------------------------


@pytest.fixture
def notified(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(alerts, "notify", lambda title, msg: sent.append((title, msg)) or True)
    return sent


def _stub_night(monkeypatch: pytest.MonkeyPatch, outcome):
    async def fake(*, force: bool = False):
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(autopilot, "_run_autopilot_cycle", fake)


def test_database_unreachable_is_recognised_through_the_chain():
    assert alerts.database_unreachable(_refused())
    assert "Docker" in alerts.describe_failure(_refused())
    assert not alerts.database_unreachable(ValueError("bad data"))


@pytest.mark.asyncio
async def test_crash_with_database_down_leaves_a_note_and_a_notification(monkeypatch, notified):
    _stub_night(monkeypatch, _refused())
    result = await autopilot.run_autopilot_cycle()
    assert result["failed"].startswith("Database unreachable")
    note = Path(result["failure_note"])
    assert note.name.endswith(".md") and "-FAILED-" in note.name
    assert note.parent == Path(get_settings().export_dir) / "autopilot"
    assert "Database unreachable" in note.read_text()
    assert len(notified) == 1 and "failed" in notified[0][0]


@pytest.mark.asyncio
async def test_circuit_breaker_is_reported(monkeypatch, notified):
    _stub_night(monkeypatch, {"skipped": "circuit_breaker:3_consecutive_failures"})
    result = await autopilot.run_autopilot_cycle()
    assert "circuit breaker" in result["failed"] and "--force" in result["failed"]
    assert len(notified) == 1


@pytest.mark.asyncio
async def test_failed_research_cycle_is_reported(monkeypatch, notified):
    _stub_night(
        monkeypatch,
        {"research_run_id": "x", "digest_path": "d.md", "research_error": "DBAPIError: gone"},
    )
    result = await autopilot.run_autopilot_cycle()
    assert result["failed"] == "Research cycle failed: DBAPIError: gone"
    assert "d.md" in Path(result["failure_note"]).read_text()
    assert len(notified) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        {"skipped": "active_or_already_ran_for_session:2026-12-18"},
        {"skipped": "disabled"},
        {"research_run_id": "x", "retests": [], "digest_path": "d.md"},
    ],
)
async def test_normal_nights_and_expected_skips_are_quiet(monkeypatch, notified, outcome):
    _stub_night(monkeypatch, outcome)
    result = await autopilot.run_autopilot_cycle()
    assert "failed" not in result
    assert notified == []


@pytest.mark.asyncio
async def test_scheduler_reports_a_run_that_ended_failed(monkeypatch):
    """A graph failure is caught and recorded on the run; the scheduler must
    still tell the autopilot that the night failed."""
    from app.scheduler import jobs

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", factory)

    async def failing_run(session, run_id, *, checkpoint=False):
        assert checkpoint is True
        run = await session.get(ResearchRun, run_id)
        run.state = ResearchRunState.FAILED.value
        run.error = "EvaluationCriticAgent failed after retries"
        return run

    monkeypatch.setattr(jobs.svc, "execute_research_run", failing_run)
    outcome = await jobs.run_scheduled_research_cycle(force=True)
    await engine.dispose()
    assert outcome.run_id is not None
    assert outcome.error == "EvaluationCriticAgent failed after retries"


# --- keeping the night's work ------------------------------------------------------


async def _run_until_critic_fails(session: AsyncSession, monkeypatch, *, checkpoint: bool):
    monkeypatch.setattr("app.services.market_data._default_download", _synthetic_download)
    monkeypatch.setattr(
        "app.services.universe.get_universe_symbols",
        lambda path=None: ["AAPL", "MSFT", "NVDA", "GOOGL"],
    )

    async def critic_drops_connection(state, session):
        raise DB_GONE

    monkeypatch.setattr("app.agents.orchestration.graph.critic_node", critic_drops_connection)
    run = await svc.create_research_run(
        session,
        CreateResearchRunRequest(
            trigger=ResearchTrigger.SCHEDULED,
            universe=["AAPL", "MSFT", "NVDA"],
            lookback_days=60,
            max_hypotheses=3,
        ),
    )
    await session.commit()
    await svc.execute_research_run(session, run.id, checkpoint=checkpoint)
    await session.commit()
    await session.refresh(run)
    kept = await session.scalar(
        select(func.count()).select_from(HypothesisRecord).where(
            HypothesisRecord.research_run_id == run.id
        )
    )
    return run, kept


@pytest.mark.asyncio
async def test_late_failure_keeps_earlier_steps_with_checkpoints(db_session, monkeypatch):  # noqa: F811
    run, kept = await _run_until_critic_fails(db_session, monkeypatch, checkpoint=True)
    assert run.state == ResearchRunState.FAILED.value
    assert "connection was closed" in (run.error or "")
    assert kept >= 1  # hypotheses (and their backtests) survived the failure


@pytest.mark.asyncio
async def test_without_checkpoints_a_late_failure_loses_the_run(db_session, monkeypatch):  # noqa: F811
    run, kept = await _run_until_critic_fails(db_session, monkeypatch, checkpoint=False)
    assert run.state == ResearchRunState.FAILED.value  # still recorded, after a rollback
    assert kept == 0


@pytest.mark.asyncio
async def test_step_retries_after_a_dropped_connection(db_session):  # noqa: F811
    run = ResearchRun(
        trigger=ResearchTrigger.SCHEDULED.value,
        state=ResearchRunState.MONITORING.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.commit()
    run_id = run.id  # the rollback expires loaded objects
    db_session.info["checkpoint"] = True
    attempts = []

    async def work():
        attempts.append(1)
        if len(attempts) == 1:
            raise DB_GONE
        return {"output_summary": {"ok": True}}

    result = await nodes._run_with_retries(db_session, run_id, "EvaluationCriticAgent", {}, work)
    await db_session.commit()
    assert result["output_summary"] == {"ok": True}
    statuses = (
        await db_session.scalars(
            select(AgentActivity.status)
            .where(AgentActivity.research_run_id == run_id)
            .order_by(AgentActivity.retry_count)
        )
    ).all()
    assert statuses == ["RETRYING", "SUCCEEDED"]
    assert await db_session.get(ResearchRun, run_id) is not None  # earlier work intact
