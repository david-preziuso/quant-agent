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
    }
    for a, b in replacements.items():
        s = s.replace(a, b)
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
    completed = [e for e in experiments if e.reached_backtest]
    if not completed:
        return None

    def key(e: ExperimentSection) -> tuple:
        cls = (e.classification or e.pipeline_outcome or "").upper()
        score = e.validation_score if e.validation_score is not None else -1
        excess = abs(e.metrics.excess_return) if e.metrics else 0.0
        return (_CLASS_RANK.get(cls, 9), -score, -excess)

    return sorted(completed, key=key)[0]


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


def _draw_equity_chart(
    pdf: FPDF,
    equity_curve: list[dict[str, Any]],
    *,
    x: float,
    y: float,
    w: float,
    h: float,
) -> None:
    """Simple strategy vs benchmark equity chart using fpdf primitives."""
    points = [
        p
        for p in equity_curve
        if isinstance(p, dict)
        and isinstance(p.get("equity"), (int, float))
        and isinstance(p.get("benchmark_equity"), (int, float))
    ]
    if len(points) < 2:
        pdf.set_xy(x, y + h / 2 - 2)
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(130, 130, 130)
        pdf.cell(w, 4, "Equity curve unavailable", align="C")
        return

    # Downsample for drawing performance / clarity
    max_pts = 160
    if len(points) > max_pts:
        step = len(points) / max_pts
        points = [points[int(i * step)] for i in range(max_pts)]

    eq = [float(p["equity"]) for p in points]
    bench = [float(p["benchmark_equity"]) for p in points]
    vals = eq + bench
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.08 if hi > lo else 0.02
    lo -= pad
    hi += pad
    span = hi - lo or 1.0

    # Frame
    pdf.set_draw_color(220, 220, 220)
    pdf.set_fill_color(252, 252, 252)
    pdf.rect(x, y, w, h, style="DF")

    def px(i: int) -> float:
        return x + (i / (len(points) - 1)) * w

    def py(v: float) -> float:
        return y + h - ((v - lo) / span) * h

    # Max drawdown shading (strategy only)
    peak = eq[0]
    peak_i = 0
    trough_i = 0
    worst = 0.0
    episode_peak = 0
    for i, v in enumerate(eq):
        if v >= peak:
            peak = v
            peak_i = i
        dd = v / peak - 1.0 if peak else 0.0
        if dd < worst:
            worst = dd
            trough_i = i
            episode_peak = peak_i

    if trough_i > episode_peak and worst < -0.001:
        pdf.set_fill_color(255, 235, 235)
        pdf.rect(
            px(episode_peak),
            y,
            max(0.4, px(trough_i) - px(episode_peak)),
            h,
            style="F",
        )

    # Benchmark (gray)
    pdf.set_draw_color(150, 150, 150)
    pdf.set_line_width(0.25)
    for i in range(1, len(points)):
        pdf.line(px(i - 1), py(bench[i - 1]), px(i), py(bench[i]))

    # Strategy (teal-ish dark)
    pdf.set_draw_color(15, 118, 110)
    pdf.set_line_width(0.45)
    for i in range(1, len(points)):
        pdf.line(px(i - 1), py(eq[i - 1]), px(i), py(eq[i]))

    if trough_i > 0:
        pdf.set_fill_color(220, 38, 38)
        pdf.circle(px(trough_i), py(eq[trough_i]), 0.7, style="F")

    # Legend
    pdf.set_font("Helvetica", "", 6.5)
    pdf.set_text_color(80, 80, 80)
    pdf.set_xy(x + 1.5, y + 1)
    pdf.cell(28, 3, "Strategy")
    pdf.set_draw_color(15, 118, 110)
    pdf.set_line_width(0.45)
    pdf.line(x + 18, y + 2.4, x + 26, y + 2.4)
    pdf.set_xy(x + 30, y + 1)
    pdf.cell(30, 3, "Benchmark")
    pdf.set_draw_color(150, 150, 150)
    pdf.set_line_width(0.25)
    pdf.line(x + 50, y + 2.4, x + 58, y + 2.4)
    if worst < -0.001:
        pdf.set_xy(x + 62, y + 1)
        pdf.set_text_color(180, 60, 60)
        pdf.cell(40, 3, _safe(f"Max DD {_pct(worst)}"))

    pdf.set_line_width(0.2)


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
            ("Backtested", str(c.strategies_backtested)),
            (
                "Outcomes",
                f"P{c.promising} / N{c.needs_more_research} / "
                f"I{c.insufficient_evidence} / R{c.rejected}",
            ),
        ]
    )
    if c.duplicates_skipped:
        pdf.muted(f"{c.duplicates_skipped} near-duplicate hypotheses skipped via research memory.")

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
    learnings = data.what_the_ai_learned[:3]
    if not learnings:
        pdf.muted("No completed-experiment learnings available.")
    for learning in learnings:
        label = learning.symbol or learning.hypothesis_title
        cls = learning.classification.value if learning.classification else ""
        prefix = f"{label}" + (f" [{cls}]" if cls else "")
        pdf.bullet(f"{prefix} — {_clip(learning.statement, 160)}")

    # Featured experiment + chart
    featured = _pick_featured(data.experiments)
    pdf.section("Featured Experiment")
    if featured is None:
        pdf.muted("No hypotheses reached backtesting in this run.")
    else:
        cls = featured.classification or featured.pipeline_outcome or "-"
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(25, 25, 25)
        pdf.cell(0, 4.5, _safe(_clip(featured.title, 90)), new_x="LMARGIN", new_y="NEXT")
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
            pdf.body(_clip(featured.hypothesis_statement, 220), size=8, leading=3.8)

        m = featured.metrics
        if m:
            pdf.metric_row(
                [
                    ("Return", _pct(m.total_return)),
                    ("Excess", _pct(m.excess_return)),
                    ("Sharpe", _num(m.sharpe)),
                    ("Max DD", _pct(m.max_drawdown)),
                    ("Win rate", _pct(m.win_rate)),
                    ("Trades", str(m.n_trades)),
                ]
            )
        else:
            pdf.muted("Metrics unavailable.")

        # Equity chart
        chart_h = 32
        if pdf.get_y() + chart_h + 28 < 285:
            pdf.set_font("Helvetica", "", 7)
            pdf.set_text_color(110, 110, 110)
            pdf.cell(0, 3.5, "Equity vs benchmark", new_x="LMARGIN", new_y="NEXT")
            _draw_equity_chart(
                pdf,
                featured.equity_curve,
                x=pdf.l_margin,
                y=pdf.get_y(),
                w=pdf.epw,
                h=chart_h,
            )
            pdf.set_y(pdf.get_y() + chart_h + 1.5)

        if featured.final_assessment:
            pdf.body(_clip(featured.final_assessment, 220), size=8, leading=3.8)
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
            pdf.body(_clip(data.what_happens_next.summary, 200), size=8.5)
        else:
            pdf.muted("No follow-up recommendations were generated.")
    else:
        for rec in recs:
            pdf.bullet(
                f"{rec.title} [{rec.priority.value}] — "
                + _clip(rec.research_question or rec.rationale, 140)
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
