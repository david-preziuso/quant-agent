"""Research Memory Agent — embedding similarity gate for duplicate hypotheses."""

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
from app.schemas.domain import Hypothesis, MemoryAction
from app.services.llm import llm_available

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


async def _lookup_previous_classification(
    session: AsyncSession,
    similar_hypothesis_id: UUID,
) -> dict:
    """Pull evaluation/report metadata for a similar prior hypothesis."""
    out: dict = {
        "previous_classification": None,
        "previous_validation_score": None,
        "previous_report_id": None,
        "previous_run_date": None,
    }
    hyp = await session.get(HypothesisRecord, similar_hypothesis_id)
    if hyp is None:
        return out

    ev = (
        await session.execute(
            select(EvaluationRecord).where(EvaluationRecord.hypothesis_id == similar_hypothesis_id)
        )
    ).scalar_one_or_none()
    if ev is not None:
        out["previous_classification"] = ev.status
        out["previous_validation_score"] = ev.validation_score
    else:
        out["previous_classification"] = hyp.pipeline_outcome or hyp.status

    report = (
        await session.execute(
            select(ReportRecord).where(ReportRecord.hypothesis_id == similar_hypothesis_id)
        )
    ).scalar_one_or_none()
    if report is not None:
        out["previous_report_id"] = report.id

    run = await session.get(ResearchRun, hyp.research_run_id)
    if run is not None and run.started_at is not None:
        out["previous_run_date"] = run.started_at.date()

    return out


class ResearchMemoryAgent:
    """Compare new hypotheses to historical embeddings; skip near-duplicates."""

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
        similar_hyp_ids: list[UUID] = []
        similar_run_ids: list[UUID] = []

        threshold = query.similarity_threshold
        for emb_row, hyp_row in rows:
            sim = cosine_similarity(vector, list(emb_row.embedding or []))
            if sim >= threshold:
                similar_hyp_ids.append(emb_row.hypothesis_id)
                similar_run_ids.append(hyp_row.research_run_id)
            if sim > best_sim:
                best_sim = sim
                best_hyp_id = emb_row.hypothesis_id
                best_run_id = hyp_row.research_run_id

        prior: dict = {}
        if best_sim >= SKIP_THRESHOLD and best_hyp_id is not None:
            prior = await _lookup_previous_classification(session, best_hyp_id)
            decision = MemoryDecision(
                hypothesis_id=hypothesis.hypothesis_id,
                action=MemoryAction.SKIP,
                similar_hypothesis_ids=similar_hyp_ids or [best_hyp_id],
                similar_run_ids=similar_run_ids or ([best_run_id] if best_run_id else []),
                reason=(
                    f"Near-duplicate of {best_hyp_id} (similarity={best_sim:.3f} ≥ {SKIP_THRESHOLD})."
                ),
                similarity_score=float(best_sim),
                previous_classification=prior.get("previous_classification"),
                previous_validation_score=prior.get("previous_validation_score"),
                previous_report_id=prior.get("previous_report_id"),
                previous_run_date=prior.get("previous_run_date"),
            )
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
            )

        if persist_embedding and decision.action != MemoryAction.SKIP:
            await self._persist_embedding(session, hypothesis.hypothesis_id, vector, model)

        logger.info(
            "memory_decision",
            hypothesis_id=str(hypothesis.hypothesis_id),
            action=decision.action.value,
            best_similarity=round(best_sim, 4) if best_sim >= 0 else None,
            model=model,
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
            "action": decision.action.value,
            "reason": decision.reason,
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
