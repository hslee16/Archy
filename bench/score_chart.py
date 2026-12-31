"""Draw archy's own score history as the chart in the README.

Keeps the last row of each day and draws it as SVG and PNG. The history workflow
publishes both to the `archy-history` branch (`scripts/publish_score.py`). To look
at it locally, after `git fetch origin archy-history`:

    uv run python bench/score_chart.py OUT_DIR

archy:owns        Point, bounds, load, main, points, render, write
"""

from __future__ import annotations

import datetime as dt
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict

ROOT = Path(__file__).resolve().parent.parent
REF = "origin/archy-history"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

WIDTH, HEIGHT = 800, 340
LEFT, RIGHT, TOP, BOTTOM = 56, 744, 76, 290
INK, MUTED, GRID, SERIES = "#0b0b0b", "#52514e", "#e4e3df", "#2a78d6"


class Point(BaseModel):
    model_config = ConfigDict(frozen=True)
    day: dt.date
    overall: float
    backfilled: bool


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True)
    return done.stdout


def points(rows: str) -> list[Point]:
    """The newest row of each day. Runs can append out of order, so sort first."""
    days: dict[dt.date, Point] = {}
    parsed = (json.loads(line) for line in rows.splitlines() if line.strip())
    for row in sorted(parsed, key=lambda row: row.get("committed_at") or row["timestamp"]):
        when = row.get("committed_at") or row["timestamp"]
        day = dt.date.fromisoformat(when[:10])
        days[day] = Point(
            day=day, overall=row["score"]["overall"], backfilled=bool(row.get("backfilled"))
        )
    return [days[day] for day in sorted(days)]


def load() -> list[Point]:
    names = sorted(_git("ls-tree", "-r", "--name-only", REF, "history").split())
    return points("\n".join(_git("show", f"{REF}:{name}") for name in names))


def bounds(values: list[float]) -> tuple[float, float]:
    """The y axis: multiples of 0.05 that hold every value with room for its label."""
    low = math.floor((min(values) - 0.005) * 20) / 20
    high = math.ceil((max(values) + 0.005) * 20) / 20
    return low, high


def _x(day: dt.date, first: dt.date, last: dt.date) -> float:
    return LEFT + (RIGHT - LEFT) * (day - first).days / max((last - first).days, 1)


def _y(value: float, axis: tuple[float, float]) -> float:
    low, high = axis
    return BOTTOM - (BOTTOM - TOP) * (value - low) / (high - low)


XY = tuple[float, float]


def _text(at: XY, body: str, anchor: str = "start", size: int = 12) -> str:
    x, y = at
    fill = INK if size > 12 else MUTED
    where = f'x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}"'
    return f'<text {where} font-size="{size}" fill="{fill}">{body}</text>'


def _line(start: XY, end: XY, stroke: str, dash: str = "") -> str:
    (x1, y1), (x2, y2) = start, end
    dashed = f' stroke-dasharray="{dash}"' if dash else ""
    ends = f'x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"'
    return f'<line {ends} stroke="{stroke}"{dashed}/>'


def _axes(first: dt.date, last: dt.date, axis: tuple[float, float]) -> list[str]:
    parts: list[str] = []
    for step in range(round(axis[0] * 20), round(axis[1] * 20) + 1):
        tick = step / 20
        parts.append(_line((LEFT, _y(tick, axis)), (RIGHT, _y(tick, axis)), GRID))
        parts.append(_text((LEFT - 8, _y(tick, axis) + 4), f"{tick:.2f}", "end"))
    month = first.replace(day=1)
    while month <= last:
        if month >= first:
            parts.append(_text((_x(month, first, last), BOTTOM + 20), f"{month:%b}", "middle"))
        month = (month + dt.timedelta(days=32)).replace(day=1)
    return parts


def _series(
    points: list[Point], first: dt.date, last: dt.date, axis: tuple[float, float]
) -> list[str]:
    path = " ".join(f"{_x(p.day, first, last):.1f},{_y(p.overall, axis):.1f}" for p in points)
    start, end = points[0], points[-1]
    stroke = f'stroke="{SERIES}" stroke-width="2" stroke-linejoin="round"'
    parts = [f'<polyline points="{path}" fill="none" {stroke}/>']
    for point, anchor, shift in ((start, "start", 0), (end, "middle", 8)):
        x, y = _x(point.day, first, last), _y(point.overall, axis)
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{SERIES}"/>')
        parts.append(_text((x + shift, y - 10), f"{point.overall:.3f}", anchor))
    return parts


def _join(points: list[Point], first: dt.date, last: dt.date) -> list[str]:
    """Mark where backfilled rows give way to rows recorded as each change merged."""
    recorded = next((p for p in points if not p.backfilled), None)
    if recorded is None:
        return []
    x = _x(recorded.day, first, last)
    return [
        _line((x, TOP), (x, BOTTOM), MUTED, "3 4"),
        _text((x - 6, BOTTOM - 8), "backfilled", "end"),
        _text((x + 6, BOTTOM - 8), "recorded"),
    ]


def _footer(low: float) -> str:
    note = f"The y axis starts at {low:.2f}. Scorer and config changes move the line too."
    return _text((16, HEIGHT - 12), note)


def render(points: list[Point]) -> str:
    first, last = points[0].day, points[-1].day
    axis = bounds([p.overall for p in points])
    body = [
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#fcfcfb"/>',
        _text((16, 28), "archy scoring its own repository", size=16),
        _text((16, 48), f"Overall score, last value of each day, {first:%d %b} to {last:%d %b %Y}"),
        *_axes(first, last, axis),
        *_join(points, first, last),
        *_series(points, first, last, axis),
        _footer(axis[0]),
    ]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="system-ui, sans-serif">\n'
        + "\n".join(body)
        + "\n</svg>\n"
    )


def write(data: list[Point], svg: Path) -> None:
    """`svg`, and its PNG beside it."""
    svg.write_text(render(data), encoding="utf-8")
    chrome = shutil.which("google-chrome") or CHROME
    subprocess.run(
        [
            chrome,
            "--headless=new",
            "--force-device-scale-factor=2",
            f"--window-size={WIDTH},{HEIGHT}",
            f"--screenshot={svg.with_suffix('.png')}",
            svg.resolve().as_uri(),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    write(load(), out / "score-history.svg")


if __name__ == "__main__":
    main()
