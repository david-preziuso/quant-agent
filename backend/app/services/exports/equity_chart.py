"""Equity chart image for PDF — styled after backtesting.py's equity section."""

from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value)[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _font(size: int) -> ImageFont.ImageFont:
    for name in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _max_drawdown_episode(equity: list[float]) -> tuple[int, int, int, float]:
    """Return (peak_i, trough_i, recovery_i_or_-1, depth) for the worst DD."""
    peak = equity[0]
    peak_i = 0
    trough_i = 0
    episode_peak = 0
    worst = 0.0
    for i, v in enumerate(equity):
        if v >= peak:
            peak = v
            peak_i = i
        dd = v / peak - 1.0 if peak else 0.0
        if dd < worst:
            worst = dd
            trough_i = i
            episode_peak = peak_i

    recovery = -1
    if trough_i > episode_peak:
        target = equity[episode_peak]
        for i in range(trough_i, len(equity)):
            if equity[i] >= target:
                recovery = i
                break
    return episode_peak, trough_i, recovery, worst


def render_equity_chart_png(
    equity_curve: list[dict[str, Any]],
    *,
    width: int = 1100,
    height: int = 340,
    title: str | None = None,
) -> bytes | None:
    """
    Render strategy vs benchmark equity with backtesting.py-like annotations:
    peak, final, max-drawdown marker, DD duration line, and underwater fill.
    """
    points = [
        p
        for p in equity_curve
        if isinstance(p, dict)
        and isinstance(p.get("equity"), (int, float))
        and isinstance(p.get("benchmark_equity"), (int, float))
    ]
    if len(points) < 2:
        return None

    # Downsample for clean lines
    max_pts = 280
    if len(points) > max_pts:
        step = len(points) / max_pts
        points = [points[int(i * step)] for i in range(max_pts)]

    eq = [float(p["equity"]) for p in points]
    bench = [float(p["benchmark_equity"]) for p in points]
    dates = [_parse_date(p.get("date")) for p in points]

    # Layout: main equity pane + small drawdown pane
    left, right, top = 56, width - 18, 36
    gap = 10
    dd_h = 70
    eq_bottom = height - 28 - dd_h - gap
    dd_top = eq_bottom + gap
    dd_bottom = height - 22
    chart_w = right - left
    eq_h = eq_bottom - top

    vals = eq + bench
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.08 if hi > lo else 0.05
    lo -= pad
    hi += pad
    span = hi - lo or 1.0

    peak_i, trough_i, recovery_i, worst = _max_drawdown_episode(eq)
    dd_end_i = recovery_i if recovery_i >= 0 else len(eq) - 1
    peak_val = eq[peak_i]
    final_val = eq[-1]
    argmax = max(range(len(eq)), key=lambda i: eq[i])

    # Drawdown series (underwater)
    running_peak = eq[0]
    dd_series: list[float] = []
    for v in eq:
        running_peak = max(running_peak, v)
        dd_series.append(v / running_peak - 1.0 if running_peak else 0.0)
    dd_lo = min(dd_series + [0.0])
    dd_span = abs(dd_lo) * 1.15 or 0.01

    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = _font(13)
    font_sm = _font(11)
    font_lg = _font(14)

    def x_at(i: int) -> float:
        return left + (i / (len(points) - 1)) * chart_w

    def y_eq(v: float) -> float:
        return top + eq_h - ((v - lo) / span) * eq_h

    def y_dd(v: float) -> float:
        # 0 at top of dd pane, more negative toward bottom
        return dd_top + ((0.0 - v) / dd_span) * (dd_bottom - dd_top)

    # Frames
    draw.rectangle([left, top, right, eq_bottom], outline=(210, 210, 210), fill=(252, 252, 252))
    draw.rectangle([left, dd_top, right, dd_bottom], outline=(210, 210, 210), fill=(252, 252, 252))

    # Light grid
    for frac in (0.25, 0.5, 0.75):
        y = top + eq_h * frac
        draw.line([(left, y), (right, y)], fill=(235, 235, 235), width=1)
        val = hi - frac * span
        label = f"{val:.2f}"
        draw.text((8, y - 7), label, fill=(140, 140, 140), font=font_sm)

    # Max DD vertical band (peak -> recovery/end), like backtesting.py duration
    if trough_i > peak_i and worst < -0.001:
        x0, x1 = x_at(peak_i), x_at(dd_end_i)
        draw.rectangle(
            [x0, top, max(x0 + 1, x1), eq_bottom],
            fill=(255, 230, 230),
        )

    # Underwater fill vs high-water mark (strategy only)
    hw = [eq[0]]
    for v in eq[1:]:
        hw.append(max(hw[-1], v))
    # polygon: equity path then reverse high-water
    poly: list[tuple[float, float]] = [(x_at(i), y_eq(eq[i])) for i in range(len(eq))]
    poly += [(x_at(i), y_eq(hw[i])) for i in range(len(eq) - 1, -1, -1)]
    draw.polygon(poly, fill=(220, 235, 245))

    # Benchmark line
    for i in range(1, len(bench)):
        draw.line(
            [(x_at(i - 1), y_eq(bench[i - 1])), (x_at(i), y_eq(bench[i]))],
            fill=(140, 140, 140),
            width=2,
        )

    # Strategy equity
    for i in range(1, len(eq)):
        draw.line(
            [(x_at(i - 1), y_eq(eq[i - 1])), (x_at(i), y_eq(eq[i]))],
            fill=(15, 118, 110),
            width=3,
        )

    # Peak / Final / Max DD markers (backtesting.py style)
    r = 5
    draw.ellipse(
        [x_at(argmax) - r, y_eq(eq[argmax]) - r, x_at(argmax) + r, y_eq(eq[argmax]) + r],
        fill=(37, 99, 235),
    )
    draw.ellipse(
        [x_at(len(eq) - 1) - r, y_eq(final_val) - r, x_at(len(eq) - 1) + r, y_eq(final_val) + r],
        fill=(15, 118, 110),
    )
    if trough_i > 0 and worst < -0.001:
        # horizontal DD duration at peak equity level
        draw.line(
            [(x_at(peak_i), y_eq(peak_val)), (x_at(dd_end_i), y_eq(peak_val))],
            fill=(220, 38, 38),
            width=2,
        )
        draw.ellipse(
            [
                x_at(trough_i) - r,
                y_eq(eq[trough_i]) - r,
                x_at(trough_i) + r,
                y_eq(eq[trough_i]) + r,
            ],
            fill=(220, 38, 38),
        )

    # Drawdown pane
    zero_y = y_dd(0.0)
    draw.line([(left, zero_y), (right, zero_y)], fill=(200, 200, 200), width=1)
    dd_poly = [(x_at(i), y_dd(dd_series[i])) for i in range(len(dd_series))]
    dd_poly += [(x_at(len(dd_series) - 1), zero_y), (x_at(0), zero_y)]
    draw.polygon(dd_poly, fill=(255, 214, 214))
    for i in range(1, len(dd_series)):
        draw.line(
            [(x_at(i - 1), y_dd(dd_series[i - 1])), (x_at(i), y_dd(dd_series[i]))],
            fill=(220, 38, 38),
            width=2,
        )
    if trough_i > 0:
        draw.ellipse(
            [
                x_at(trough_i) - 4,
                y_dd(dd_series[trough_i]) - 4,
                x_at(trough_i) + 4,
                y_dd(dd_series[trough_i]) + 4,
            ],
            fill=(185, 28, 28),
        )

    # Date ticks
    tick_idxs = [0, len(points) // 4, len(points) // 2, (3 * len(points)) // 4, len(points) - 1]
    for i in tick_idxs:
        d = dates[i]
        if d is None:
            continue
        draw.line([(x_at(i), dd_bottom), (x_at(i), dd_bottom + 4)], fill=(150, 150, 150), width=1)
        label = d.strftime("%Y-%m")
        draw.text((x_at(i) - 22, dd_bottom + 5), label, fill=(110, 110, 110), font=font_sm)

    # Title + legend (Peak / Final / Max DD)
    hdr = title or "Equity"
    draw.text((left, 8), hdr, fill=(30, 30, 30), font=font_lg)

    legend_y = 10
    lx = left + 200
    items = [
        ((15, 118, 110), f"Equity  Final {final_val:.3f}"),
        ((37, 99, 235), f"Peak {eq[argmax]:.3f}"),
        ((140, 140, 140), f"Benchmark  {bench[-1]:.3f}"),
    ]
    if worst < -0.001:
        start_d = dates[peak_i]
        end_d = dates[dd_end_i]
        days = ""
        if start_d and end_d:
            days = f"  {(end_d - start_d).days}d"
        items.append(((220, 38, 38), f"Max DD {worst * 100:.1f}%{days}"))

    for color, label in items:
        draw.ellipse([lx, legend_y + 2, lx + 8, legend_y + 10], fill=color)
        draw.text((lx + 12, legend_y), label, fill=(60, 60, 60), font=font_sm)
        lx += 11 + int(draw.textlength(label, font=font_sm)) + 18

    # Pane labels
    draw.text((left + 4, top + 4), "Equity (relative)", fill=(120, 120, 120), font=font_sm)
    draw.text((left + 4, dd_top + 4), "Drawdown", fill=(120, 120, 120), font=font_sm)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
