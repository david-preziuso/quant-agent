"""Canonical experiment lineage — keep symbols/universes from overwriting each other."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.schemas.domain import Hypothesis


def origin_symbol(hypothesis: Hypothesis) -> str | None:
    if hypothesis.asset_universe:
        return str(hypothesis.asset_universe[0]).upper()
    return None


def build_lineage_fields(
    *,
    origin_hypothesis: Hypothesis,
    matched_prior_id: str | UUID | None = None,
    matched_prior_title: str | None = None,
    matched_prior_symbol: str | None = None,
    prior_classification: str | None = None,
    similarity: float | None = None,
    experiment_universe: list[str] | None = None,
    experiment_mode: str | None = None,
    follow_up_kind: str | None = None,
    unresolved_reason: str | None = None,
    unresolved_question: str | None = None,
    evidence_gate_target: str | None = None,
) -> dict[str, Any]:
    """
    Distinct lineage fields that must never overwrite one another.

    origin_* = current hypothesis that triggered research
    matched_* = Research Memory prior (may be a different symbol)
    experiment_* = what is actually being tested now
    """
    origin = origin_symbol(origin_hypothesis)
    universe = [s.upper() for s in (experiment_universe or origin_hypothesis.asset_universe)]
    mode = experiment_mode or (
        "EVENT_STUDY" if len(universe) >= 5 else "PORTFOLIO"
    )
    # Cross-sectional / event-study experiments must not get an arbitrary single-symbol label.
    representative = None if mode == "EVENT_STUDY" else (universe[0] if universe else origin)
    return {
        "origin_hypothesis_id": str(origin_hypothesis.hypothesis_id),
        "origin_hypothesis_symbol": origin,
        "origin_hypothesis_title": origin_hypothesis.title,
        "hypothesis_family": origin_hypothesis.hypothesis_type.value,
        "matched_prior_hypothesis_id": str(matched_prior_id) if matched_prior_id else None,
        "matched_prior_title": matched_prior_title,
        "matched_prior_symbol": (
            matched_prior_symbol.upper() if matched_prior_symbol else None
        ),
        "prior_classification": prior_classification,
        "similarity_score": similarity,
        "experiment_universe": universe,
        "experiment_mode": mode,
        "representative_asset": representative,
        "result_symbol": representative,
        "follow_up_kind": follow_up_kind,
        "unresolved_reason": unresolved_reason,
        "unresolved_question": unresolved_question,
        "evidence_gate_target": evidence_gate_target,
    }


def cross_sectional_title(
    *,
    hyp_type: str,
    origin_symbol: str | None,
    matched_prior_symbol: str | None = None,
) -> str:
    """Title that does not invent a single-symbol result label."""
    family = hyp_type.replace("_", " ").lower()
    if matched_prior_symbol and origin_symbol and matched_prior_symbol != origin_symbol:
        return (
            f"Cross-sectional expansion of {origin_symbol}-derived {family} hypothesis "
            f"reusing {matched_prior_symbol}-derived rule"
        )
    if origin_symbol:
        return (
            f"Cross-sectional expansion of {origin_symbol}-derived "
            f"{family} hypothesis"
        )
    return f"Cross-sectional expansion of {family} hypothesis"


def format_lineage_presentation(lineage: dict[str, Any] | None) -> str:
    """
    Explicit, non-mixed lineage wording for reports/PDF/learnings.

    Distinguishes origin hypothesis, matched prior research, and experiment universe.
    """
    lineage = lineage or {}
    origin = lineage.get("origin_hypothesis_symbol")
    matched = lineage.get("matched_prior_symbol")
    universe = lineage.get("experiment_universe") or []
    mode = lineage.get("experiment_mode") or ""
    family = (lineage.get("hypothesis_family") or "").replace("_", " ").lower()
    n = len(universe) if isinstance(universe, list) else 0

    bits: list[str] = []
    if origin:
        bits.append(f"Origin hypothesis: {origin}")
    if matched:
        if origin and matched != origin:
            bits.append(
                f"Matched prior research: {matched}-derived rule "
                f"(distinct from origin {origin})"
            )
        else:
            bits.append(f"Matched prior research: {matched}")
    if mode == "EVENT_STUDY" or n >= 5:
        bits.append(f"Experiment universe: {n} supported assets (cross-sectional)")
        if origin and matched and origin != matched:
            bits.append(
                f"Cross-sectional {origin}-derived experiment reusing a "
                f"{matched}-derived {family or 'research'} rule"
            )
        elif origin:
            bits.append(
                f"Cross-sectional expansion of {origin}-derived "
                f"{family or 'research'} hypothesis"
            )
    elif lineage.get("representative_asset") or origin:
        bits.append(
            f"Single-symbol experiment: "
            f"{lineage.get('representative_asset') or origin}"
        )
    return ". ".join(bits) + ("." if bits else "")


def experiment_subject_phrase(lineage: dict[str, Any] | None, *, fallback_title: str) -> str:
    """Subject phrase for learning prose — never 'experiment on AAPL' for cross-section."""
    lineage = lineage or {}
    mode = lineage.get("experiment_mode") or ""
    universe = lineage.get("experiment_universe") or []
    origin = lineage.get("origin_hypothesis_symbol")
    matched = lineage.get("matched_prior_symbol")
    n = len(universe) if isinstance(universe, list) else 0
    if mode == "EVENT_STUDY" or n >= 5:
        if origin and matched and origin != matched:
            return (
                f"the cross-sectional {origin}-derived experiment reusing a "
                f"{matched}-derived rule (“{fallback_title}”)"
            )
        if origin:
            return (
                f"the cross-sectional expansion of the {origin}-derived hypothesis "
                f"(“{fallback_title}”)"
            )
        return f"the cross-sectional experiment (“{fallback_title}”)"
    sym = lineage.get("representative_asset") or origin
    if sym:
        return f"the experiment on {sym} (“{fallback_title}”)"
    return f"the experiment (“{fallback_title}”)"


def assert_lineage_symbols_distinct(lineage: dict[str, Any]) -> bool:
    """Test helper: origin vs matched prior symbols remain distinct fields."""
    return (
        "origin_hypothesis_symbol" in lineage
        and "matched_prior_symbol" in lineage
        and "experiment_universe" in lineage
    )
