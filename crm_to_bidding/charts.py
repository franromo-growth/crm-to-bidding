"""Two small charts, written as SVG by hand so the repo needs no plotting library."""

from __future__ import annotations

import math

FONT = 'font-family="-apple-system, Segoe UI, Helvetica, Arial, sans-serif"'
INK, MUTED, GRID = "#1f2328", "#59636e", "#d1d9e0"
BLUE, GREY, RED = "#0969da", "#8c959f", "#cf222e"


def _frame(width: int, height: int, title: str, body: list[str]) -> str:
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" aria-label="{title}">',
            f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
            f'<text x="16" y="26" {FONT} font-size="15" font-weight="600" fill="{INK}">'
            f"{title}</text>",
            *body,
            "</svg>",
            "",
        ]
    )


def _text(x, y, label, anchor="start", colour=MUTED, size=12) -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" {FONT} font-size="{size}" fill="{colour}" '
        f'text-anchor="{anchor}">{label}</text>'
    )


def capture_chart(capture: dict, market: str) -> str:
    """Click-ID capture rate, four-week average: one market against the rest."""
    width, height, left, right, top, bottom = 720, 300, 52, 16, 48, 36
    weeks = capture[market]["weeks"]
    index = {w: i for i, w in enumerate(weeks)}

    def series(markets: list[str]) -> list[tuple[int, float]]:
        totals = [[0, 0] for _ in weeks]
        for m in markets:
            for week, (captured, n) in zip(capture[m]["weeks"], capture[m]["counts"], strict=True):
                if week in index:
                    totals[index[week]][0] += captured
                    totals[index[week]][1] += n
        points = []
        for i in range(3, len(weeks)):
            captured = sum(t[0] for t in totals[i - 3 : i + 1])
            n = sum(t[1] for t in totals[i - 3 : i + 1])
            if n:
                points.append((i, captured / n))
        return points

    low, high = 0.5, 1.0

    def x(i: float) -> float:
        return left + (width - left - right) * i / (len(weeks) - 1)

    def y(rate: float) -> float:
        return top + (height - top - bottom) * (high - rate) / (high - low)

    body = []
    for rate in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
        body.append(
            f'<line x1="{left}" x2="{width - right}" y1="{y(rate):.1f}" y2="{y(rate):.1f}" '
            f'stroke="{GRID}" stroke-width="1"/>'
        )
        body.append(_text(left - 8, y(rate) + 4, f"{rate:.0%}", "end"))
    for i, week in enumerate(weeks):
        if week.day <= 7 and week.month in (1, 4, 7, 10):
            body.append(_text(x(i), height - 12, week.strftime("%b %Y"), "middle"))
    result = capture[market]
    if result["alarm_week"] is not None:
        for key, label, anchor in (
            ("drop_start", "drop starts", "end"),
            ("alarm_week", "alarm", "start"),
        ):
            position = x(index[result[key]])
            body.append(
                f'<line x1="{position:.1f}" x2="{position:.1f}" y1="{top}" '
                f'y2="{height - bottom}" stroke="{RED}" stroke-width="1" stroke-dasharray="4 3"/>'
            )
            offset = -5 if anchor == "end" else 5
            body.append(_text(position + offset, height - bottom - 8, label, anchor, RED))
    others = [m for m in capture if m != market]
    for points, colour, label in (
        (series(others), GREY, "other markets"),
        (series([market]), BLUE, market),
    ):
        path = " ".join(f"{x(i):.1f},{y(rate):.1f}" for i, rate in points)
        body.append(f'<polyline points="{path}" fill="none" stroke="{colour}" stroke-width="2"/>')
        last_i, last_rate = points[-1]
        body.append(_text(x(last_i) - 4, y(last_rate) - 8, label, "end", colour))
    title = f"Share of leads that arrive with a click ID, four-week average: {market}"
    return _frame(width, height, title, body)


def blending_chart(step, title: str) -> str:
    """A step's rate by market: counted directly, and after blending with the average."""
    markets = sorted(step.raw["market"], key=lambda m: -step.raw["market"][m].records)
    width, left, right, top, row = 720, 150, 24, 56, 34
    height = top + row * len(markets) + 40
    rates = [step.raw["market"][m].probability for m in markets]
    blended = {m: a / (a + b) for m, (a, b) in step.blended["market"].items()}
    high = math.ceil(max(rates + list(blended.values())) * 20 + 0.2) / 20
    low = math.floor(min(rates + list(blended.values())) * 20 - 0.2) / 20

    def x(rate: float) -> float:
        return left + (width - left - right) * (rate - low) / (high - low)

    body = []
    ticks = round((high - low) * 20)
    for i in range(ticks + 1):
        rate = low + i / 20
        body.append(
            f'<line x1="{x(rate):.1f}" x2="{x(rate):.1f}" y1="{top - 8}" '
            f'y2="{height - 34}" stroke="{GRID}" stroke-width="1"/>'
        )
        body.append(_text(x(rate), height - 16, f"{rate:.0%}", "middle"))
    average = step.base.probability
    body.append(
        f'<line x1="{x(average):.1f}" x2="{x(average):.1f}" y1="{top - 8}" '
        f'y2="{height - 34}" stroke="{INK}" stroke-width="1" stroke-dasharray="4 3"/>'
    )
    body.append(_text(x(average) + 5, height - 40, "all markets", "start", INK))
    for i, market in enumerate(markets):
        centre = top + row * i + row / 2
        estimate = step.raw["market"][market]
        label = f"{market} ({estimate.records} records)"
        body.append(_text(left - 12, centre + 4, label, "end", INK))
        body.append(
            f'<line x1="{x(estimate.probability):.1f}" x2="{x(blended[market]):.1f}" '
            f'y1="{centre}" y2="{centre}" stroke="{GREY}" stroke-width="1.5"/>'
        )
        body.append(
            f'<circle cx="{x(estimate.probability):.1f}" cy="{centre}" r="5" fill="#ffffff" '
            f'stroke="{GREY}" stroke-width="2"/>'
        )
        body.append(f'<circle cx="{x(blended[market]):.1f}" cy="{centre}" r="5" fill="{BLUE}"/>')
    legend = 26
    body.append(
        f'<circle cx="{width - 250}" cy="{legend - 4}" r="5" fill="#ffffff" stroke="{GREY}" '
        f'stroke-width="2"/>'
    )
    body.append(_text(width - 240, legend, "counted directly"))
    body.append(f'<circle cx="{width - 120}" cy="{legend - 4}" r="5" fill="{BLUE}"/>')
    body.append(_text(width - 110, legend, "after blending"))
    return _frame(width, height, title, body)
