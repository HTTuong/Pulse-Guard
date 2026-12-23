"""The quality dashboard: one self-contained HTML file made from the run history (09/02).

No script libraries and no network: the charts are SVG written here, the colors are the
validated default palette of the dataviz method (light and dark), and every chart has its table
under it, so nothing depends on seeing a color. A small script only shows the tooltip.

Charts: failed tests per run by class (stacked), flaky rate per run, test time per run, the
slowest tests of the latest run. Numbers come from `qa.summary`.
"""

import math
from collections.abc import Callable
from html import escape

from qa.classify import (
    AUTOMATION_DEFECT,
    INFRASTRUCTURE,
    PRODUCT_DEFECT,
    TEST_DATA,
    TIMING,
    UNCLASSIFIED,
)
from qa.summary import CLASSES, FlakyTest, RunRow, SlowTest, Summary

# Class -> CSS variable. Slots 1-5 of the default categorical palette, in order; "unclassified"
# is a neutral gray because it is the absence of a class, not a category of its own.
CLASS_VAR = {
    PRODUCT_DEFECT: "--c1",
    AUTOMATION_DEFECT: "--c2",
    INFRASTRUCTURE: "--c3",
    TIMING: "--c4",
    TEST_DATA: "--c5",
    UNCLASSIFIED: "--c-none",
}
LABEL = {
    PRODUCT_DEFECT: "Product defect",
    AUTOMATION_DEFECT: "Automation defect",
    INFRASTRUCTURE: "Infrastructure",
    TIMING: "Timing",
    TEST_DATA: "Test data",
    UNCLASSIFIED: "Unclassified",
}

W, H = 720, 230
LEFT, RIGHT, TOP, BOTTOM = 48, 12, 14, 34

CSS = """
.viz-root{color-scheme:light;--surface:#fff;--card:#f6f6f6;--text:#191919;--muted:#666;--grid:#e6e6e6;
--c1:#257de0;--c2:#f47230;--c3:#00b894;--c4:#f2a600;--c5:#ee7fac;--c-none:#8a8a8a;--seq:#257de0;
--bad:#dc3c3d;--good:#0aac23}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
--surface:#191919;--card:#232323;--text:#efefef;--muted:#9c9c9c;--grid:#333;
--c1:#338ced;--c2:#e76624;--c3:#00a888;--c4:#d28e05;--c5:#e24d8b;--seq:#338ced}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface:#191919;--card:#232323;--text:#efefef;
--muted:#9c9c9c;--grid:#333;--c1:#338ced;--c2:#e76624;--c3:#00a888;--c4:#d28e05;--c5:#e24d8b;--seq:#338ced}
body{margin:0;background:var(--surface,#fff)}
.viz-root{background:var(--surface);color:var(--text);font:14px/1.45 system-ui,sans-serif;
max-width:960px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 2px}
.sub{color:var(--muted);margin:0 0 12px;font-size:13px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:16px 0}
.tile{background:var(--card);border-radius:8px;padding:12px 14px}
.tile .v{font-size:28px;font-weight:600;line-height:1.2}.tile .l{color:var(--muted);font-size:12px}
svg{width:100%;height:auto;display:block}
svg text{fill:var(--muted);font-size:11px}
.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--muted);stroke-width:1;opacity:.5}
.line{fill:none;stroke:var(--seq);stroke-width:2;stroke-linejoin:round}
.dot{fill:var(--seq);stroke:var(--surface);stroke-width:2}
.hit rect{fill:transparent}.hit .cross{stroke:var(--muted);stroke-width:1;opacity:0}
.hit:hover .cross,.hit:focus .cross{opacity:.7}.hit:hover rect{fill:var(--grid);opacity:.35}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12px;color:var(--text);margin:4px 0}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
table{border-collapse:collapse;width:100%;font-size:12px;margin-top:8px}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--grid)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
details{margin-top:6px}summary{cursor:pointer;color:var(--muted);font-size:12px}
.empty{color:var(--muted);padding:16px;background:var(--card);border-radius:8px}
#tip{position:fixed;pointer-events:none;background:var(--text);color:var(--surface);padding:6px 9px;
border-radius:6px;font:12px system-ui,sans-serif;white-space:pre;display:none;z-index:9}
code{font-size:12px}
"""

SCRIPT = """
const tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el=>{
 el.addEventListener('mousemove',e=>{tip.textContent=el.dataset.tip;tip.style.display='block';
  tip.style.left=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8)+'px';tip.style.top=(e.clientY+14)+'px'});
 el.addEventListener('mouseleave',()=>tip.style.display='none');
});
"""


def short(seconds: float) -> str:
    if seconds >= 120:
        return f"{int(seconds // 60)} min {int(seconds % 60):02d} s"
    return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"


def time_axis(longest: float) -> tuple[float, Callable[[float], str]]:
    """The top of a time axis and its labels, in one unit: seconds, or minutes from 2 min up."""
    if longest >= 120:
        return nice_max(longest / 60) * 60, lambda v: f"{v / 60:g} min"
    return nice_max(longest), lambda v: f"{v:g} s"


def nice_max(value: float) -> float:
    """A round upper end for an axis: 1, 2, 5 times a power of ten."""
    if value <= 0:
        return 1.0
    exponent = math.floor(math.log10(value))
    for step in (1, 2, 5, 10):
        if value <= step * 10**exponent:
            return float(step * 10**exponent)
    return float(10 ** (exponent + 1))


def label_of(row: RunRow) -> str:
    return row.at[5:10] or row.run_id  # "12-23"


def frame(top: float, fmt: Callable[[float], str]) -> tuple[list[str], float]:
    """Gridlines and y labels for 0..top; returns the svg parts and the scale (px per unit)."""
    plot_h = H - TOP - BOTTOM
    parts = []
    for n in range(5):
        value = top * n / 4
        y = H - BOTTOM - plot_h * n / 4
        parts.append(f'<line class="grid" x1="{LEFT}" x2="{W - RIGHT}" y1="{y:.1f}" y2="{y:.1f}"/>')
        text = fmt(value)
        parts.append(
            f'<text x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">{escape(text)}</text>'
        )
    return parts, plot_h / top


def x_positions(count: int) -> tuple[list[float], float]:
    slot = (W - LEFT - RIGHT) / max(count, 1)
    return [LEFT + slot * (n + 0.5) for n in range(count)], slot


def x_labels(rows: list[RunRow], centers: list[float]) -> list[str]:
    every = max(1, math.ceil(len(rows) / 8))
    return [
        f'<text x="{x:.1f}" y="{H - BOTTOM + 16}" text-anchor="middle">{escape(label_of(row))}</text>'
        for n, (x, row) in enumerate(zip(centers, rows, strict=True))
        if n % every == 0
    ]


def svg(label: str, parts: list[str]) -> str:
    return (
        f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(label)}">'
        + "".join(parts)
        + "</svg>"
    )


def hit_band(x: float, slot: float, tip: str) -> str:
    return (
        f'<g class="hit" data-tip="{escape(tip)}" tabindex="0">'
        f'<rect x="{x - slot / 2:.1f}" y="{TOP}" width="{slot:.1f}" height="{H - TOP - BOTTOM}"/>'
        f'<line class="cross" x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{H - BOTTOM}"/></g>'
    )


def run_title(row: RunRow) -> str:
    return f"run {row.run_id} · {row.commit[:7]} · {row.at[:16].replace('T', ' ')} · {row.event}"


def failures_chart(rows: list[RunRow]) -> str:
    """Stacked columns: failed tests per run, one segment per class."""
    top = nice_max(max((r.failed for r in rows), default=0))
    parts, scale = frame(top, lambda v: f"{v:.0f}")
    centers, slot = x_positions(len(rows))
    width = min(slot * 0.6, 36)
    for x, row in zip(centers, rows, strict=True):
        y = float(H - BOTTOM)
        for category in CLASSES:
            count = row.by_class.get(category, 0)
            if not count:
                continue
            height = count * scale
            y -= height
            parts.append(
                f'<rect x="{x - width / 2:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
                f'rx="2" fill="var({CLASS_VAR[category]})" stroke="var(--surface)" stroke-width="2"/>'
            )
    parts.append(
        f'<line class="axis" x1="{LEFT}" x2="{W - RIGHT}" y1="{H - BOTTOM}" y2="{H - BOTTOM}"/>'
    )
    parts += x_labels(rows, centers)
    for x, row in zip(centers, rows, strict=True):
        lines = [run_title(row), f"{row.failed} failed of {row.tests}"] + [
            f"  {LABEL[c]}: {n}" for c, n in row.by_class.items() if n
        ]
        parts.append(hit_band(x, slot, "\n".join(lines)))
    return svg("Failed tests per run, split by failure class", parts)


def line_chart(
    rows: list[RunRow],
    values: list[float],
    fmt: Callable[[float], str],
    label: str,
    what: str,
    tip_fmt: Callable[[float], str] | None = None,
    top: float | None = None,
) -> str:
    top = top or nice_max(max(values, default=0))
    parts, scale = frame(top, fmt)
    centers, slot = x_positions(len(rows))
    points = [(x, H - BOTTOM - v * scale) for x, v in zip(centers, values, strict=True)]
    parts.append(
        f'<line class="axis" x1="{LEFT}" x2="{W - RIGHT}" y1="{H - BOTTOM}" y2="{H - BOTTOM}"/>'
    )
    if len(points) > 1:
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        parts.append(f'<polyline class="line" points="{path}"/>')
    parts += [f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="4"/>' for x, y in points]
    parts += x_labels(rows, centers)
    for (x, _), row, value in zip(points, rows, values, strict=True):
        parts.append(hit_band(x, slot, f"{run_title(row)}\n{what}: {(tip_fmt or fmt)(value)}"))
    return svg(label, parts)


def slowest_chart(tests: list[SlowTest]) -> str:
    """Horizontal bars, one hue; the id is the label, so it is cut from the left."""
    row_h = 22
    height = TOP + row_h * len(tests) + 8
    top = nice_max(max((t.duration for t in tests), default=0))
    left = 330
    parts = []
    for n, t in enumerate(tests):
        y = TOP + n * row_h
        width = (W - left - 70) * t.duration / top
        name = t.test_id if len(t.test_id) <= 52 else "…" + t.test_id[-51:]
        parts.append(f'<text x="{left - 8}" y="{y + 12}" text-anchor="end">{escape(name)}</text>')
        parts.append(
            f'<g data-tip="{escape(t.test_id)}\n{short(t.duration)}">'
            f'<rect x="{left}" y="{y}" width="{max(width, 2):.1f}" height="14" rx="3" fill="var(--seq)"/>'
            f'<text x="{left + max(width, 2) + 6:.1f}" y="{y + 12}">{short(t.duration)}</text></g>'
        )
    return (
        f'<svg viewBox="0 0 {W} {height}" role="img" aria-label="The slowest tests of the latest run">'
        + "".join(parts)
        + "</svg>"
    )


def tile(value: str, label: str) -> str:
    return f'<div class="tile"><div class="v">{escape(value)}</div><div class="l">{escape(label)}</div></div>'


def runs_table(rows: list[RunRow]) -> str:
    head = (
        "<tr><th>Run</th><th>Commit</th><th>When</th><th>Event</th><th class=n>Tests</th>"
        "<th class=n>Failed</th><th class=n>Flaky</th><th class=n>Flaky rate</th>"
        "<th class=n>Test time</th></tr>"
    )
    body = "".join(
        f"<tr><td>{escape(r.run_id)}</td><td><code>{escape(r.commit[:7])}</code></td>"
        f"<td>{escape(r.at[:16].replace('T', ' '))}</td><td>{escape(r.event)}</td>"
        f"<td class=n>{r.tests}</td><td class=n>{r.failed}</td><td class=n>{r.flaky_tests}</td>"
        f"<td class=n>{r.flaky_rate:.1%}</td><td class=n>{short(r.duration)}</td></tr>"
        for r in reversed(rows)
    )
    return f"<details><summary>Table of the runs</summary><table>{head}{body}</table></details>"


def failures_table(rows: list[RunRow]) -> str:
    head = "<tr><th>Run</th>" + "".join(f"<th class=n>{LABEL[c]}</th>" for c in CLASSES) + "</tr>"
    body = "".join(
        f"<tr><td>{escape(r.run_id)}</td>"
        + "".join(f"<td class=n>{r.by_class.get(c, 0)}</td>" for c in CLASSES)
        + "</tr>"
        for r in reversed(rows)
    )
    return f"<details><summary>Table of the failures by class</summary><table>{head}{body}</table></details>"


def flaky_table(found: list[FlakyTest]) -> str:
    if not found:
        return '<p class="empty">No flaky test in the last runs.</p>'
    head = (
        "<tr><th>Test</th><th class=n>Flip rate</th><th class=n>Failed / runs</th>"
        "<th>Class of its failure</th></tr>"
    )
    body = "".join(
        f"<tr><td>{escape(f.test_id)}</td><td class=n>{f.flip_rate:.2f}</td>"
        f"<td class=n>{f.failures} / {f.runs}</td><td>{escape(LABEL.get(f.category, '-'))}</td></tr>"
        for f in found
    )
    return f"<table>{head}{body}</table>"


def legend() -> str:
    return (
        '<div class="legend">'
        + "".join(
            f'<span><i style="background:var({CLASS_VAR[c]})"></i>{LABEL[c]}</span>'
            for c in CLASSES
        )
        + "</div>"
    )


def render(summary: Summary, generated: str = "") -> str:
    rows = summary.rows
    if not rows:
        body = '<p class="empty">No run in the history yet. Run <code>python -m qa record</code> first.</p>'
        return page(body)
    latest = rows[-1]
    first = rows[0]
    tiles = "".join(
        [
            tile(f"{latest.pass_rate:.1%}", "passed in the latest run"),
            tile(str(latest.tests), "tests in the latest run"),
            tile(str(latest.failed), "failed in the latest run"),
            tile(str(len(summary.flaky)), "flaky candidates in the last runs"),
            tile(short(latest.duration), "test time of the latest run"),
        ]
    )
    one = len(rows) < 2
    note = (
        '<p class="sub">Only one run so far: the lines need at least two to show a trend.</p>'
        if one
        else ""
    )
    sections = [
        f"<h1>PulseGuard quality</h1><p class=sub>{len(rows)} run(s), {escape(first.at[:10])} to "
        f"{escape(latest.at[:10])}{' · ' + escape(generated) if generated else ''}</p>{note}",
        f'<div class="tiles">{tiles}</div>',
        "<h2>Failed tests per run</h2>"
        "<p class=sub>Split by the class the rules give the failure (docs/quality-tools.md).</p>"
        + legend()
        + failures_chart(rows)
        + failures_table(rows),
        "<h2>Flaky rate</h2>"
        "<p class=sub>Share of the tests of a run that passed and failed on one commit, or changed "
        "result in at least 30 % of the last 5 runs.</p>"
        + line_chart(
            rows,
            [r.flaky_rate for r in rows],
            lambda v: f"{v:.1%}",
            "Flaky rate per run",
            "flaky rate",
        ),
        "<h2>Test time per run</h2>"
        "<p class=sub>Sum of the durations of the tests, not the wall clock of the CI job.</p>"
        + line_chart(
            rows,
            [r.duration for r in rows],
            time_axis(max(r.duration for r in rows))[1],
            "Test time per run",
            "test time",
            short,
            time_axis(max(r.duration for r in rows))[0],
        ),
        "<h2>Slowest tests of the latest run</h2>" + slowest_chart(summary.slowest),
        "<h2>Flaky candidates</h2>" + flaky_table(summary.flaky),
        "<h2>All runs</h2>" + runs_table(rows),
    ]
    return page("".join(sections))


def page(body: str) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>PulseGuard quality</title><style>{CSS}</style></head>"
        f'<body><div class="viz-root">{body}<div id="tip"></div></div><script>{SCRIPT}</script></body></html>'
    )
