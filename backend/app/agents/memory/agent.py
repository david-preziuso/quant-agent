"""Research Memory Agent — embedding similarity gate with follow-up decisions."""

from __future__ import annotations

import hashlib
import math
import re
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    EvaluationRecord,
    HypothesisEmbedding,
    HypothesisRecord,
    ReportRecord,
    ResearchRun,
)
from app.logging_config import get_logger
from app.schemas.agents import MemoryDecision, SimilarityQuery
from app.schemas.domain import MemoryAction
from app.services.experiment_equivalence import same_tested_rule
from app.services.llm import llm_available
from app.services.methodology import METHODOLOGY_VERSION, is_current
from app.services.memory_followup import (
    PriorExperimentEvidence,
    decide_near_duplicate_action,
)

logger = get_logger(__name__)

SKIP_THRESHOLD = 0.92
EXTEND_THRESHOLD = 0.85
FALLBACK_DIM = 256
FALLBACK_MODEL = "hash-bow-v1"
OPENAI_EMBED_MODEL = "text-embedding-3-small"

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def bag_of_words_embedding(text: str, dim: int = FALLBACK_DIM) -> list[float]:
    """Deterministic hash / bag-of-words vector for offline tests (no network)."""
    vec = [0.0] * dim
    for token in _tokenize(text):
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign
    return _l2_normalize(vec)


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return vec
    return [v / norm for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    dot = sum(a[i] * b[i] for i in range(n))
    na = math.sqrt(sum(a[i] * a[i] for i in range(n)))
    nb = math.sqrt(sum(b[i] * b[i] for i in range(n)))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return float(dot / (na * nb))


def embed_text(text: str, *, force_fallback: bool = False) -> tuple[list[float], str]:
    """Return (embedding, model_name). Uses OpenAI when keyed; else hash-BoW."""
    if not force_fallback and llm_available():
        try:
            from openai import OpenAI

            settings = get_settings()
            client = OpenAI(api_key=settings.openai_api_key)
            resp = client.embeddings.create(model=OPENAI_EMBED_MODEL, input=text)
            vec = list(resp.data[0].embedding)
            return _l2_normalize(vec), OPENAI_EMBED_MODEL
        except Exception as exc:  # noqa: BLE001
            logger.warning("embedding_openai_failed_falling_back", error=str(exc))

    return bag_of_words_embedding(text), FALLBACK_MODEL


async def _lookup_prior_evidence(
    session: AsyncSession,
    similar_hypothesis_id: UUID,
) -> PriorExperimentEvidence:
    """Pull evaluation/report/backtest metadata for a similar prior hypothesis."""
    hyp = await session.get(HypothesisRecord, similar_hypothesis_id)
    title = hyp.title if hyp else "prior experiment"
    payload = (hyp.payload or {}) if hyp else {}
    generation = int(getattr(hyp, "research_generation", 0) or 0) if hyp else 0
    universe = list(payload.get("asset_universe") or [])
    hyp_type = payload.get("hypothesis_type")
    holding = payload.get("holding_period")

    classification = None
    validation_score = None
    risk_flags: list[str] = []
    weaknesses: list[str] = []
    metrics: dict[str, float] = {}
    n_trades = 0
    report_id = None
    run_date = None

    if hyp is not None:
        classification = hyp.pipeline_outcome or hyp.status
        # Walk to an evaluated ancestor/self if this node is only a pending follow-up marker
        from app.services.experiment_equivalence import is_pending_memory_state

        cursor = hyp
        visited: set[UUID] = set()
        while (
            cursor is not None
            and is_pending_memory_state(cursor.pipeline_outcome or cursor.status)
            and cursor.parent_hypothesis_id
            and cursor.parent_hypothesis_id not in visited
        ):
            visited.add(cursor.id)
            parent = await session.get(HypothesisRecord, cursor.parent_hypothesis_id)
            if parent is None:
                break
            cursor = parent
            classification = parent.pipeline_outcome or parent.status

        evidence_hyp_id = cursor.id if cursor is not None else similar_hypothesis_id
        ev = (
            await session.execute(
                select(EvaluationRecord).where(
                    EvaluationRecord.hypothesis_id == evidence_hyp_id
                )
            )
        ).scalar_one_or_none()
        if ev is not None:
            classification = ev.status
            validation_score = ev.validation_score
            ep = ev.payload or {}
            risk_flags = list(ep.get("risk_flags") or [])
            weaknesses = list(ep.get("weaknesses") or [])
            similar_hypothesis_id = evidence_hyp_id
            if cursor is not None:
                title = cursor.title
                payload = cursor.payload or {}
                generation = int(cursor.research_generation or 0)
                universe = list(payload.get("asset_universe") or [])
                hyp_type = payload.get("hypothesis_type")
                holding = payload.get("holding_period")

        report = (
            await session.execute(
                select(ReportRecord).where(ReportRecord.hypothesis_id == similar_hypothesis_id)
            )
        ).scalar_one_or_none()
        if report is not None:
            report_id = report.id
            rp = report.payload or {}
            if not weaknesses:
                weaknesses = list(rp.get("weaknesses") or [])
            if not risk_flags:
                risk_flags = list(rp.get("risk_flags") or [])

        # Prefer joined backtest if available via relationship load
        from app.db.models import BacktestResultRecord

        bt = (
            await session.execute(
                select(BacktestResultRecord).where(
                    BacktestResultRecord.hypothesis_id == similar_hypothesis_id
                )
            )
        ).scalar_one_or_none()
        if bt is not None and bt.metrics:
            for k, v in (bt.metrics or {}).items():
                try:
                    metrics[str(k)] = float(v)
                except (TypeError, ValueError):
                    continue
            n_trades = int(metrics.get("n_trades") or len(bt.trades or []))

        run = await session.get(ResearchRun, hyp.research_run_id)
        if run is not None and run.started_at is not None:
            run_date = run.started_at.date()

    evidence = PriorExperimentEvidence(
        hypothesis_id=similar_hypothesis_id,
        title=title,
        classification=classification,
        validation_score=validation_score,
        n_trades=n_trades,
        metrics=metrics,
        risk_flags=risk_flags,
        weaknesses=weaknesses,
        research_generation=generation,
        asset_universe=universe,
        hypothesis_type=str(hyp_type) if hyp_type else None,
        holding_period=int(holding) if holding is not None else None,
    )
    # Stash report/run date on object for callers via attributes
    evidence._report_id = report_id  # type: ignore[attr-defined]
    evidence._run_date = run_date  # type: ignore[attr-defined]
    return evidence


# Memory-created placeholders: they hold no evidence of their own, only a
# pointer to the prior experiment they matched.
_MEMORY_POINTER_STATES = frozenset({"FOLLOW_UP_CREATED", "PROPOSED", "QUEUED"})
_MAX_POINTER_HOPS = 6


def _matched_prior_id(memory_metadata) -> UUID | None:
    mem = memory_metadata if isinstance(memory_metadata, dict) else {}
    raw = (
        (mem.get("similar_hypothesis_ids") or [None])[0]
        or mem.get("previous_hypothesis_id")
        or mem.get("duplicate_hypothesis_id")
    )
    try:
        return UUID(str(raw)) if raw else None
    except ValueError:
        return None


async def _current_evidence_ids(session: AsyncSession, ids: list[UUID]) -> set[UUID]:
    """Hypotheses whose evidence is current.

    * A backtest counts if it carries the current methodology stamp.
    * An in-flight hypothesis (generated / being backtested) counts: it will
      run under the current methodology.
    * A memory placeholder (FOLLOW_UP_CREATED etc.) has no evidence of its own;
      follow its pointer to the experiment it matched and judge that instead.
      Otherwise a placeholder created from old-engine evidence would block the
      idea forever, since its follow-up may never execute.
    """
    from app.db.models import BacktestResultRecord
    from app.services.experiment_equivalence import is_pending_memory_state

    out: set[UUID] = set()
    for start in ids:
        node, seen = start, set()
        for _ in range(_MAX_POINTER_HOPS):
            if node is None or node in seen:
                break
            seen.add(node)
            bt = (
                await session.execute(
                    select(BacktestResultRecord.metrics).where(
                        BacktestResultRecord.hypothesis_id == node
                    )
                )
            ).first()
            if bt is not None:
                if is_current(bt[0]):
                    out.add(start)
                break
            row = (
                await session.execute(
                    select(
                        HypothesisRecord.pipeline_outcome,
                        HypothesisRecord.status,
                        HypothesisRecord.memory_metadata,
                    ).where(HypothesisRecord.id == node)
                )
            ).first()
            if row is None:
                break
            state = (row[0] or row[1] or "").upper()
            if state in _MEMORY_POINTER_STATES:
                node = _matched_prior_id(row[2])
                continue
            if is_pending_memory_state(state):
                out.add(start)
            break
    return out


class ResearchMemoryAgent:
    """Compare new hypotheses to historical embeddings; reason + follow up on near-dupes."""

    async def run(
        self,
        session: AsyncSession,
        query: SimilarityQuery,
        *,
        persist_embedding: bool = True,
        force_fallback: bool = False,
    ) -> MemoryDecision:
        hypothesis = query.hypothesis
        text = hypothesis.hypothesis_statement or hypothesis.title
        vector, model = embed_text(text, force_fallback=force_fallback)

        rows = (
            await session.execute(
                select(HypothesisEmbedding, HypothesisRecord)
                .join(
                    HypothesisRecord,
                    HypothesisRecord.id == HypothesisEmbedding.hypothesis_id,
                )
                .where(HypothesisEmbedding.hypothesis_id != hypothesis.hypothesis_id)
            )
        ).all()

        best_sim = -1.0
        best_hyp_id: UUID | None = None
        best_run_id: UUID | None = None
        best_gen = -1
        similar_hyp_ids: list[UUID] = []
        similar_run_ids: list[UUID] = []

        threshold = query.similarity_threshold
        candidate_payload = hypothesis.model_dump(mode="json")
        scored: list[tuple[float, int, UUID, UUID]] = []
        for emb_row, hyp_row in rows:
            sim = cosine_similarity(vector, list(emb_row.embedding or []))
            if sim >= SKIP_THRESHOLD and same_tested_rule(candidate_payload, hyp_row.payload) is False:
                # Same words, different experiment (follow-up statements are
                # often generic templates): never reuse its result or skip this
                # one as a duplicate. It can still count as related work.
                sim = min(sim, SKIP_THRESHOLD - 0.001)
            gen = int(getattr(hyp_row, "research_generation", 0) or 0)
            if sim >= threshold:
                similar_hyp_ids.append(emb_row.hypothesis_id)
                similar_run_ids.append(hyp_row.research_run_id)
            scored.append((sim, gen, emb_row.hypothesis_id, hyp_row.research_run_id))

        stale_match: tuple[float, int, UUID, UUID] | None = None
        if scored:
            # Near-duplicates only count as "already tested" when their evidence
            # was produced under the current methodology (or is a pending
            # follow-up that will be). Older evidence is stale: re-test.
            dupes = [s for s in scored if s[0] >= SKIP_THRESHOLD]
            if dupes:
                current = await _current_evidence_ids(session, [s[2] for s in dupes])
                fresh = [s for s in dupes if s[2] in current]
                if not fresh:
                    stale_match = max(dupes, key=lambda s: s[0])
                    scored = [s for s in scored if s[0] < SKIP_THRESHOLD]
                else:
                    scored = [s for s in scored if s[0] < SKIP_THRESHOLD or s[2] in current]
        if scored:
            max_sim = max(s[0] for s in scored)
            # Among near-best matches, prefer deeper research generations so
            # completed follow-ups supersede the original weak experiment.
            near = [s for s in scored if s[0] >= max_sim - 0.05]
            best_sim, best_gen, best_hyp_id, best_run_id = max(
                near, key=lambda s: (s[1], s[0])
            )

        if stale_match is not None and best_sim < SKIP_THRESHOLD:
            s_sim, _s_gen, s_hyp, s_run = stale_match
            decision = MemoryDecision(
                hypothesis_id=hypothesis.hypothesis_id,
                action=MemoryAction.PROCEED,
                similar_hypothesis_ids=similar_hyp_ids or [s_hyp],
                similar_run_ids=similar_run_ids or [s_run],
                reason=(
                    f"Near-duplicate of prior work {s_hyp} (similarity={s_sim:.3f}), but that "
                    "evidence was produced under an outdated backtest methodology "
                    f"(current version {METHODOLOGY_VERSION}); re-testing under the current one."
                ),
                similarity_score=float(s_sim),
                previous_hypothesis_id=s_hyp,
                disposition="RETEST_STALE_EVIDENCE",
            )
        elif best_sim >= SKIP_THRESHOLD and best_hyp_id is not None:
            prior = await _lookup_prior_evidence(session, best_hyp_id)
            follow = decide_near_duplicate_action(
                candidate=hypothesis,
                prior=prior,
                similarity=float(best_sim),
            )
            report_id = getattr(prior, "_report_id", None)
            run_date = getattr(prior, "_run_date", None)
            lineage = {
                "generated_hypothesis_id": str(hypothesis.hypothesis_id),
                "matched_prior_hypothesis_id": str(prior.hypothesis_id),
                "similarity_score": float(best_sim),
                "prior_conclusion": prior.classification,
                "action_taken": follow.action.value,
                "follow_up_kind": follow.follow_up_kind,
                "disposition": follow.disposition,
                "unresolved_reason": follow.unresolved_reason,
            }
            decision = MemoryDecision(
                hypothesis_id=hypothesis.hypothesis_id,
                action=follow.action,
                similar_hypothesis_ids=similar_hyp_ids or [best_hyp_id],
                similar_run_ids=similar_run_ids or ([best_run_id] if best_run_id else []),
                reason=follow.reason,
                similarity_score=float(best_sim),
                previous_classification=prior.classification,
                previous_validation_score=prior.validation_score,
                previous_report_id=report_id,
                previous_run_date=run_date,
                previous_hypothesis_id=prior.hypothesis_id,
                previous_title=prior.title,
                previous_n_trades=prior.n_trades,
                previous_metrics=dict(prior.metrics),
                previous_risk_flags=list(prior.risk_flags),
                previous_weaknesses=list(prior.weaknesses),
                follow_up_kind=follow.follow_up_kind,
                follow_up_title=follow.title,
                follow_up_research_question=follow.research_question,
                follow_up_proposed_change=follow.proposed_change,
                follow_up_rationale=follow.rationale,
                unresolved_reason=follow.unresolved_reason,
                disposition=follow.disposition,
                lineage=lineage,
            )
            # Backward-compat: treat DUPLICATE_REJECT similarly to legacy SKIP for storage
            if follow.action == MemoryAction.DUPLICATE_REJECT:
                # Keep SKIP alias in metadata for older consumers
                pass
            await self._store_memory_metadata(session, hypothesis.hypothesis_id, decision)
        elif best_sim >= EXTEND_THRESHOLD and best_hyp_id is not None:
            decision = MemoryDecision(
                hypothesis_id=hypothesis.hypothesis_id,
                action=MemoryAction.EXTEND,
                similar_hypothesis_ids=similar_hyp_ids or [best_hyp_id],
                similar_run_ids=similar_run_ids or ([best_run_id] if best_run_id else []),
                reason=(
                    f"Similar prior work {best_hyp_id} (similarity={best_sim:.3f}); "
                    "flagged to EXTEND / build on prior findings."
                ),
                similarity_score=float(best_sim),
                previous_hypothesis_id=best_hyp_id,
                disposition="PENDING",
            )
        else:
            decision = MemoryDecision(
                hypothesis_id=hypothesis.hypothesis_id,
                action=MemoryAction.PROCEED,
                similar_hypothesis_ids=similar_hyp_ids,
                similar_run_ids=similar_run_ids,
                reason=(
                    f"No close historical match (best_similarity={max(best_sim, 0.0):.3f})."
                ),
                similarity_score=float(best_sim) if best_sim >= 0 else None,
                disposition="PENDING",
            )

        # Persist embedding for novel / extending / follow-up paths (not pure rejects)
        if persist_embedding and decision.action not in {
            MemoryAction.DUPLICATE_REJECT,
            MemoryAction.SKIP,
        }:
            await self._persist_embedding(session, hypothesis.hypothesis_id, vector, model)

        logger.info(
            "memory_decision",
            hypothesis_id=str(hypothesis.hypothesis_id),
            action=decision.action.value,
            best_similarity=round(best_sim, 4) if best_sim >= 0 else None,
            model=model,
            disposition=decision.disposition,
        )
        return decision

    async def _store_memory_metadata(
        self,
        session: AsyncSession,
        hypothesis_id: UUID,
        decision: MemoryDecision,
    ) -> None:
        row = await session.get(HypothesisRecord, hypothesis_id)
        if row is None:
            return
        meta = {
            "similarity_score": decision.similarity_score,
            "similar_hypothesis_ids": [str(x) for x in decision.similar_hypothesis_ids],
            "similar_run_ids": [str(x) for x in decision.similar_run_ids],
            "previous_classification": decision.previous_classification,
            "previous_validation_score": decision.previous_validation_score,
            "previous_report_id": (
                str(decision.previous_report_id) if decision.previous_report_id else None
            ),
            "previous_run_date": (
                decision.previous_run_date.isoformat()
                if isinstance(decision.previous_run_date, date)
                else decision.previous_run_date
            ),
            "previous_hypothesis_id": (
                str(decision.previous_hypothesis_id)
                if decision.previous_hypothesis_id
                else None
            ),
            "previous_title": decision.previous_title,
            "previous_n_trades": decision.previous_n_trades,
            "previous_metrics": decision.previous_metrics,
            "previous_risk_flags": decision.previous_risk_flags,
            "previous_weaknesses": decision.previous_weaknesses,
            "action": decision.action.value,
            "reason": decision.reason,
            "follow_up_kind": decision.follow_up_kind,
            "follow_up_title": decision.follow_up_title,
            "follow_up_research_question": decision.follow_up_research_question,
            "follow_up_proposed_change": decision.follow_up_proposed_change,
            "unresolved_reason": decision.unresolved_reason,
            "disposition": decision.disposition,
            "lineage": decision.lineage,
        }
        row.memory_metadata = meta
        payload = dict(row.payload or {})
        payload["memory_metadata"] = meta
        row.payload = payload
        await session.flush()

    async def _persist_embedding(
        self,
        session: AsyncSession,
        hypothesis_id: UUID,
        embedding: list[float],
        model: str,
    ) -> None:
        row = (
            await session.execute(
                select(HypothesisEmbedding).where(
                    HypothesisEmbedding.hypothesis_id == hypothesis_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            session.add(
                HypothesisEmbedding(
                    hypothesis_id=hypothesis_id,
                    embedding=embedding,
                    model=model,
                )
            )
        else:
            row.embedding = embedding
            row.model = model
        await session.flush()
