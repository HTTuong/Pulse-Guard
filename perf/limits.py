"""Find the limits (lesson 32/01): the same world, a series of runs, each with more load than the
one before, and one table of what each run measured.

    python -m perf.limits --beds 50 --seconds 40 --out reports/perf/limits.md

A fresh world is built (perf/world.py, no monitor processes), then these series run on it:

  ingest   N monitors (IngestUser) posting a batch a second:      N = 10, 20, 30, 40, 50
  viewers  V open central views of the 50-patient ward, no ingest:  V = 1 to 240
  ward     50 monitors posting, and V open central views:           V = 5, 20

Each run is a Locust process of its own (`--reset-stats`, so the first seconds, while users start,
are not in the numbers). The table has what each run measured; whether it is inside the budget of
docs/performance.md is for the reader to see, not a column here.
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from perf.world import build

SERIES: list[tuple[str, int, int]] = [
    # name, monitors, viewers
    *[(f"ingest{n}", n, 0) for n in (10, 20, 30, 40, 50)],
    *[(f"viewers{v}", 0, v) for v in (1, 5, 10, 20, 40, 80, 160, 240)],
    *[(f"ward50_v{v}", 50, v) for v in (5, 20, 160)],
]


def number(text: str) -> float:
    """A number of Locust's CSV; "N/A" where a run had no request to measure."""
    try:
        return float(text)
    except ValueError:
        return 0.0


def run_locust(
    name: str, world: Path, monitors: int, viewers: int, seconds: int, outdir: Path
) -> dict[str, dict[str, float]]:
    classes = (["IngestUser"] if monitors else []) + (["DashboardUser"] if viewers else [])
    env = {
        **os.environ,
        "PULSEGUARD_PERF_WORLD": str(world),
        "PULSEGUARD_PERF_MONITORS": str(monitors),
    }
    prefix = outdir / name
    command = [
        sys.executable, "-m", "locust", "-f", "perf/locustfile.py", "--headless",
        "-u", str(monitors + viewers), "-r", "20", "-t", f"{seconds}s", "--reset-stats",
        "--csv", str(prefix), "--only-summary", *classes,
    ]  # fmt: skip
    with (outdir / f"{name}.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=False)  # noqa: S603
    found: dict[str, dict[str, float]] = {}
    with Path(f"{prefix}_stats.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            found[row["Name"]] = {
                "n": number(row["Request Count"]),
                "fail": number(row["Failure Count"]),
                "rps": number(row["Requests/s"]),
                "p50": number(row["50%"]),
                "p95": number(row["95%"]),
                "max": number(row["Max Response Time"]),
            }
    return found


def table(results: dict[str, dict[str, dict[str, float]]]) -> str:
    header = (
        "| run | monitors | viewers | batches/s | ingest p50 / p95 ms | ingest failed "
        "| overview req/s | overview p50 / p95 ms | overview failed |"
    )
    lines = [header, "|---|---|---|---|---|---|---|---|---|"]
    for name, monitors, viewers in SERIES:
        if name not in results:
            continue
        ingest = results[name].get("POST /ingest/batches", {})
        overview = results[name].get("GET /overview", {})
        lines.append(
            f"| {name} | {monitors} | {viewers} | {ingest.get('rps', 0):.1f} "
            f"| {ingest.get('p50', 0):.0f} / {ingest.get('p95', 0):.0f} "
            f"| {int(ingest.get('fail', 0))} | {overview.get('rps', 0):.1f} "
            f"| {overview.get('p50', 0):.0f} / {overview.get('p95', 0):.0f} "
            f"| {int(overview.get('fail', 0))} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--beds", type=int, default=50)
    parser.add_argument("--seconds", type=int, default=40)
    parser.add_argument("--out", type=Path, default=Path("reports/perf/limits.md"))
    parser.add_argument("--workers", type=int, default=1, help="backend worker processes")
    parser.add_argument("--only", default="", help="comma-separated run names")
    parser.add_argument(
        "--admin-url",
        default="postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres",
    )
    args = parser.parse_args()
    outdir = args.out.parent / args.out.stem
    outdir.mkdir(parents=True, exist_ok=True)
    world = outdir / "world.json"
    system = build(args.beds, 0, world, args.admin_url, args.workers)
    results: dict[str, dict[str, dict[str, float]]] = {}
    try:
        for name, monitors, viewers in SERIES:
            if args.only and name not in args.only.split(","):
                continue
            started = time.time()
            results[name] = run_locust(name, world, monitors, viewers, args.seconds, outdir)
            print(f"{name}: {time.time() - started:.0f} s", flush=True)
    finally:
        system.down()
    args.out.with_suffix(".json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    args.out.write_text(table(results), encoding="utf-8")
    print(table(results))


if __name__ == "__main__":
    main()
