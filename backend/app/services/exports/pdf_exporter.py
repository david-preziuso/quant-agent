"""PDF exporter — one-page AI Quant Research Brief."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from fpdf import FPDF
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import ResearchExport, ResearchRun
from app.logging_config import get_logger
from app.services.exports.equity_chart import render_equity_chart_png
from app.services.exports.report_data import ExperimentSection, ResearchReportData, build_research_report_data

logger = get_logger(__name__)

OPPORTUNITY_SCORE_DISCLAIMER = (
    "Research Opportunity Score represents research priority based on unusual market "
    "conditions. It does not represent expected return, investment quality, or "
    "probability of strategy success."
)

_CLASS_RANK = {
    "PROMISING": 0,
    "NEEDS_MORE_RESEARCH": 1,
    "INSUFFICIENT_EVIDENCE": 2,
    "REJECTED": 3,
}


def build_pdf_filename(run_id: UUID, run_date: date | None = None) -> str:
    d = run_date or datetime.now(timezone.utc).date()
    short = str(run_id).replace("-", "")[:8]
    return f"quant-lab-research-{d.isoformat()}-{short}.pdf"


def _safe(text: Any) -> str:
    """FPDF core fonts are Latin-1; normalize common unicode punctuation."""
    if text is None:
        return ""
    s = str(text)
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u00a0": " ",
        "\u2193": "->",
        "\u2192": "->",
        "\u2260": "!=",
        "\u2265": ">=",
        "\u2264": "<=",
    }
    for a, b in replacements.items():
        s = s.replace(a, b)
    # Common malformed "need ? 20" from ≥ stripped earlier upstream
    s = s.replace("need ? ", "need at least ")
    return s.encode("latin-1", errors="replace").decode("latin-1")


def _pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.1%}"


def _num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def _clip(text: str | None, limit: int) -> str:
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 3)].rstrip() + "..."


def _pick_featured(experiments: list[ExperimentSection]) -> ExperimentSection | None:
    """Prefer a fresh backtest; otherwise a memory-reused / follow-up lineage experiment."""
    with_curve = [e for e in experiments if len(e.equity_curve) >= 2]
    fresh = [e for e in with_curve if e.reached_backtest]
    pool = fresh or with_curve
    if not pool:
        # Prefer memory follow-up lineage even without a curve
        memoryish = [
            e
            for e in experiments
            if e.skipped_duplicate
            or (e.pipeline_outcome or "")
            in {"FOLLOW_UP_CREATED", "SKIPPED_DUPLICATE", "DUPLICATE_REJECTED"}
        ]
        completed = [e for e in experiments if e.reached_backtest]
        pool = memoryish or completed
        if not pool:
            return None

    def key(e: ExperimentSection) -> tuple:
        cls = (e.classification or e.previous_classification or e.pipeline_outcome or "").upper()
        score = e.validation_score if e.validation_score is not None else -1
        excess = abs(e.metrics.excess_return) if e.metrics else 0.0
        mem_penalty = 1 if e.equity_from_memory or e.skipped_duplicate else 0
        has_follow = 0 if (e.memory_follow_up_title or e.followup_title) else 1
        return (mem_penalty, has_follow, _CLASS_RANK.get(cls, 9), -score, -excess)

    return sorted(pool, key=key)[0]


class ResearchBriefPDF(FPDF):
    def __init__(self, run_date: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self.run_date = run_date
        self.set_auto_page_break(auto=True, margin=14)
        self.set_margins(14, 12, 14)

    def footer(self) -> None:
        self.set_y(-11)
        self.set_font("Helvetica", "I", 7)
        self.set_text_color(130, 130, 130)
        self.cell(
            0,
            6,
            _safe(
                "Research only · no trading · historical results do not guarantee future performance"
            ),
            align="C",
        )

    def h_rule(self) -> None:
        self.set_draw_color(210, 210, 210)
        y = self.get_y()
        self.line(14, y, 196, y)
        self.ln(3)

    def section(self, title: str) -> None:
        self.ln(1.5)
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(30, 30, 30)
        self.cell(0, 5, _safe(title.upper()), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(45, 45, 45)
        self.line(14, self.get_y(), 52, self.get_y())
        self.ln(2)

    def body(self, text: str, *, size: int = 9, leading: float = 4.4) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", size)
        self.set_text_color(40, 40, 40)
        self.multi_cell(0, leading, _safe(text), new_x="LMARGIN", new_y="NEXT")

    def muted(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "I", 7.5)
        self.set_text_color(110, 110, 110)
        self.multi_cell(0, 3.8, _safe(text), new_x="LMARGIN", new_y="NEXT")

    def bullet(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(40, 40, 40)
        self.multi_cell(0, 4.0, _safe(f"- {text}"), new_x="LMARGIN", new_y="NEXT")

    def metric_row(self, items: list[tuple[str, str]]) -> None:
        """Compact label/value chips across the page width."""
        if not items:
            return
        col_w = self.epw / len(items)
        y0 = self.get_y()
        for i, (label, value) in enumerate(items):
            x = self.l_margin + i * col_w
            self.set_xy(x, y0)
            self.set_font("Helvetica", "", 6.5)
            self.set_text_color(120, 120, 120)
            self.cell(col_w, 3.2, _safe(label.upper()))
            self.set_xy(x, y0 + 3.2)
            self.set_font("Helvetica", "B", 9)
            self.set_text_color(25, 25, 25)
            self.cell(col_w, 4.5, _safe(value))
        self.set_y(y0 + 8.5)


def _embed_equity_chart(
    pdf: FPDF,
    equity_curve: list[dict[str, Any]],
    *,
    title: str | None = None,
) -> bool:
    """Render and embed a backtesting.py-style equity/drawdown chart. Returns True if drawn."""
    png = render_equity_chart_png(equity_curve, title=title)
    if not png:
        return False
    # Keep ~1 page: chart ~48mm tall
    chart_h = 48
    if pdf.get_y() + chart_h + 18 > 285:
        return False
    import tempfile
    from pathlib import Path

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp.write(png)
        path = Path(tmp.name)
    try:
        pdf.image(str(path), x=pdf.l_margin, y=pdf.get_y(), w=pdf.epw, h=chart_h)
        pdf.set_y(pdf.get_y() + chart_h + 1.5)
    finally:
        path.unlink(missing_ok=True)
    return True


def render_research_report_pdf(data: ResearchReportData) -> bytes:
    """Render a shareable ~1-page research brief PDF."""
    run_date = (
        data.started_at.date().isoformat()
        if data.started_at
        else datetime.now(timezone.utc).date().isoformat()
    )
    pdf = ResearchBriefPDF(run_date=run_date)
    pdf.add_page()

    # Masthead
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(15, 15, 15)
    pdf.cell(0, 7, "QUANT LAB", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(70, 70, 70)
    pdf.cell(0, 5, "AI Research Brief", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    pdf.set_font("Helvetica", "", 7.5)
    pdf.set_text_color(110, 110, 110)
    short_id = str(data.research_run_id).replace("-", "")[:8]
    pdf.cell(
        0,
        3.5,
        _safe(f"{run_date}  ·  {data.trigger}  ·  {data.state}  ·  run {short_id}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)
    pdf.h_rule()

    # Executive takeaway
    pdf.section("Executive Summary")
    summary = data.executive_summary or data.headline or "No executive summary available."
    pdf.body(_clip(summary, 420), size=9, leading=4.2)
    if data.headline and data.headline != summary:
        pdf.muted(data.headline)

    # Funnel snapshot
    c = data.counts
    pdf.section("Run Snapshot")
    pdf.metric_row(
        [
            ("Assets", str(c.assets_analyzed)),
            ("Anomalies", str(c.anomalies_detected)),
            ("Opportunities", str(c.opportunities_identified)),
            ("Hypotheses", str(c.hypotheses_generated)),
            ("Memory hits", str(getattr(c, "memory_matches", 0) or c.duplicates_skipped)),
            ("Follow-ups", str(getattr(c, "followups_generated", 0) or getattr(c, "follow_ups_created", 0))),
        ]
    )
    pdf.metric_row(
        [
            ("Backtested", str(c.strategies_backtested)),
            ("Promising", str(c.promising)),
            ("Needs more", str(c.needs_more_research)),
            ("Insufficient", str(c.insufficient_evidence)),
            ("Rejected", str(c.rejected)),
            ("Dup reject", str(getattr(c, "duplicate_rejected", 0))),
        ]
    )
    if c.duplicates_skipped or getattr(c, "follow_ups_created", 0):
        pdf.muted(
            f"Research Memory: {c.duplicates_skipped} legacy skips, "
            f"{getattr(c, 'follow_ups_created', 0)} follow-ups created, "
            f"{getattr(c, 'duplicate_rejected', 0)} duplicate rejects."
        )

    # Market observations (top 3)
    pdf.section("Market Observations")
    obs = data.market_observations[:3]
    if not obs:
        pdf.muted("No synthesized market observations for this run.")
    for o in obs:
        pdf.bullet(
            f"{o.symbol} (score {o.research_opportunity_score}/100) — "
            + _clip(o.statement, 140)
        )
    if len(data.market_observations) > 3:
        pdf.muted(f"+{len(data.market_observations) - 3} more on the dashboard")

    # What the AI learned
    pdf.section("What the AI Learned")
    learnings = data.what_the_ai_learned[:4]
    if not learnings:
        pdf.muted("No research-memory or completed-experiment learnings available.")
    for learning in learnings:
        kind = getattr(learning, "learning_kind", None)
        kind_label = ""
        if kind is not None:
            kind_label = f" [{kind.value}]" if hasattr(kind, "value") else f" [{kind}]"
        label = learning.symbol or learning.hypothesis_title
        cls = learning.classification.value if learning.classification else ""
        prefix = f"{label}" + (f" [{cls}]" if cls else "") + kind_label
        pdf.bullet(f"{prefix} — {_clip(learning.statement, 160)}")

    # Featured experiment + chart
    featured = _pick_featured(data.experiments)
    pdf.section("Featured Experiment")
    if featured is None:
        if data.counts.duplicates_skipped or getattr(data.counts, "follow_ups_created", 0):
            pdf.muted(
                "No newly backtested experiment this run — Research Memory matched "
                "prior work and proposed follow-ups where evidence was unresolved."
            )
        else:
            pdf.muted("No hypotheses reached backtesting in this run.")
    else:
        display_title = featured.title
        cls = featured.classification or featured.pipeline_outcome or "-"
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(25, 25, 25)
        pdf.cell(0, 4.5, _safe(_clip(display_title, 90)), new_x="LMARGIN", new_y="NEXT")

        if featured.skipped_duplicate or featured.equity_from_memory:
            sim = featured.duplicate_similarity
            pdf.muted(
                "Source: Research Memory"
                + (f"  ·  Similarity: {sim:.2f}" if isinstance(sim, (int, float)) else "")
                + (
                    f"  ·  Previous Status: {featured.previous_classification}"
                    if featured.previous_classification
                    else ""
                )
            )
            if featured.unresolved_reason:
                pdf.body(
                    _clip(f"Why unresolved: {featured.unresolved_reason}", 180),
                    size=8,
                    leading=3.8,
                )
            action = featured.memory_action or featured.disposition or "MEMORY_REUSED"
            follow_title = featured.memory_follow_up_title or featured.followup_title
            follow_status = featured.memory_follow_up_status or featured.followup_status
            if follow_title:
                pdf.body(
                    _clip(
                        f"Action this run: proposed follow-up “{follow_title}” "
                        f"({follow_status or 'PROPOSED'} / NOT QUEUED unless autonomous queue enabled).",
                        200,
                    ),
                    size=8,
                    leading=3.8,
                )
            else:
                pdf.muted(f"Action this run: {action} — not re-backtested as a near-duplicate.")
        else:
            pdf.muted(
                f"{cls}"
                + (
                    f"  ·  empirical {featured.validation_score}/100"
                    if featured.validation_score is not None
                    else ""
                )
                + (
                    f"  ·  {featured.backtest_start} to {featured.backtest_end}"
                    if featured.backtest_start and featured.backtest_end
                    else ""
                )
                + (f"  ·  bench {featured.benchmark}" if featured.benchmark else "")
            )
            if featured.hypothesis_statement:
                pdf.body(_clip(featured.hypothesis_statement, 180), size=8, leading=3.8)

        if featured.score_components:
            comps = "; ".join(
                f"{k} {int(round(v))}" for k, v in featured.score_components.items()
            )
            pdf.muted(f"Opportunity score drivers: {comps}")

        m = featured.metrics
        if m:
            pdf.metric_row(
                [
                    ("Return", _pct(m.total_return)),
                    ("Port. excess", _pct(m.excess_return)),
                    (
                        "Event excess",
                        _pct(m.event_mean_excess_return)
                        if m.event_mean_excess_return is not None
                        else "-",
                    ),
                    ("Sharpe", _num(m.sharpe)),
                    ("Max DD", _pct(m.max_drawdown)),
                    ("Trades", str(m.n_trades)),
                ]
            )
        else:
            pdf.muted("Metrics unavailable.")

        drawn = _embed_equity_chart(
            pdf,
            featured.equity_curve,
            title="Equity vs benchmark",
        )
        if not drawn and featured.equity_curve:
            pdf.muted("Equity curve available but could not be rendered in this brief.")
        elif not featured.equity_curve:
            pdf.muted("Equity curve unavailable for this experiment.")

        if featured.final_assessment:
            pdf.body(_clip(featured.final_assessment, 160), size=8, leading=3.8)
        elif featured.weaknesses:
            pdf.muted("Weaknesses: " + "; ".join(featured.weaknesses[:2]))

        others = [
            e
            for e in data.experiments
            if e.reached_backtest and e.hypothesis_id != featured.hypothesis_id
        ]
        if others:
            bits = []
            for e in others[:3]:
                label = e.classification or e.pipeline_outcome or "-"
                bits.append(f"{_clip(e.title, 40)} ({label})")
            pdf.muted("Also backtested: " + "; ".join(bits))

    # Next research
    pdf.section("Recommended Next")
    recs = data.recommendations[:2]
    if not recs:
        if data.what_happens_next and data.what_happens_next.summary:
            pdf.body(_clip(data.what_happens_next.summary, 220), size=8.5)
        else:
            pdf.muted("No follow-up recommendations were generated.")
    else:
        for rec in recs:
            status = rec.status.value if hasattr(rec.status, "value") else str(rec.status)
            queue_label = (
                "QUEUED"
                if status == "QUEUED"
                else "PROPOSED / NOT QUEUED"
            )
            pdf.bullet(
                f"[{queue_label}] {rec.title} [{rec.priority.value}] — "
                + _clip(rec.research_question or rec.rationale, 140)
            )
        if data.what_happens_next and data.what_happens_next.queued_count == 0:
            pdf.muted(
                "Follow-ups above are proposed from experiment/memory state; "
                "they are not queued unless autonomous follow-up execution is enabled."
            )
        if len(data.recommendations) > 2:
            pdf.muted(f"+{len(data.recommendations) - 2} more follow-ups on the dashboard")

    # Tiny disclaimer
    pdf.ln(2)
    pdf.h_rule()
    pdf.muted(
        "AI forms hypotheses; calculations and backtests are deterministic. "
        + OPPORTUNITY_SCORE_DISCLAIMER
        + " Full drill-down lives in the Quant Lab dashboard."
    )

    out = pdf.output()
    if isinstance(out, (bytes, bytearray)):
        return bytes(out)
    return str(out).encode("latin-1", errors="replace")


async def export_research_run_pdf(
    session: AsyncSession,
    run_id: UUID,
    *,
    export_dir: Path | None = None,
) -> ResearchExport:
    """Write PDF for a research run and persist a ResearchExport row."""
    run = await session.get(ResearchRun, run_id)
    if run is None:
        raise ValueError(f"Research run {run_id} not found")

    settings = get_settings()
    out_dir = Path(export_dir) if export_dir is not None else settings.export_path
    run_date = run.started_at.date() if run.started_at else datetime.now(timezone.utc).date()
    file_name = build_pdf_filename(run.id, run_date)
    file_path = out_dir / file_name

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        data = await build_research_report_data(
            session, run_id, persist_recommendations=False
        )
        pdf_bytes = render_research_report_pdf(data)
        file_path.write_bytes(pdf_bytes)

        export = ResearchExport(
            research_run_id=run.id,
            export_type="PDF",
            file_name=file_name,
            file_path=str(file_path),
            status="SUCCEEDED",
            error=None,
        )
        session.add(export)
        await session.flush()
        logger.info(
            "research_pdf_exported",
            research_run_id=str(run.id),
            file_path=str(file_path),
            bytes=len(pdf_bytes),
        )
        return export
    except Exception as exc:  # noqa: BLE001
        logger.exception("research_pdf_export_failed", research_run_id=str(run.id))
        export = ResearchExport(
            research_run_id=run.id,
            export_type="PDF",
            file_name=file_name,
            file_path=str(file_path),
            status="FAILED",
            error=str(exc),
        )
        session.add(export)
        await session.flush()
        return export
