"""Command line of the quality tools.

python -m qa classify reports/junit.xml reports/robot/output.xml
python -m qa rerun reports/junit.xml --times 3
python -m qa record reports/junit.xml --run-id 123 --commit abc1234 --event schedule
python -m qa flaky
python -m qa dashboard --out reports/qa/dashboard.html          (09/02)
"""

import argparse
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from qa import dashboard, flaky, history, summary
from qa.classify import classify
from qa.flaky import FLAKY, STABLE_FAIL
from qa.rerun import rerun
from qa.results import FAILED, Result, parse

HISTORY = Path("reports/qa/history.jsonl")


def read_all(paths: list[Path]) -> list[Result]:
    return [r for path in paths for r in parse(path)]


def first_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[0][:100] if lines else ""


def cmd_classify(args: argparse.Namespace) -> int:
    results = read_all(args.files)
    failed = [r for r in results if r.status == FAILED]
    counts: Counter[str] = Counter()
    for r in failed:
        c = classify(r)
        if c is None:
            continue
        counts[c.category] += 1
        print(f"{c.category:18} {c.rule:14} {r.test_id}\n{'':33}{first_line(r.message)}")
    print(
        f"\n{len(results)} tests, {len(failed)} failed: "
        + (", ".join(f"{k} {v}" for k, v in counts.most_common()) or "none")
    )
    return 1 if failed else 0


def cmd_rerun(args: argparse.Namespace) -> int:
    attempts = rerun(read_all(args.files), args.times, args.out)
    judged = [v for v in flaky.verdicts(attempts) if v.failures]
    for v in judged:
        cls = v.classification
        category = cls.category if cls else "-"
        print(f"{v.outcome:5} {v.failures}/{v.attempts} failed  {category:18} {v.test_id}")
    if args.record:
        run = history.Run(
            args.run_id, args.commit, datetime.now(UTC).isoformat(), "rerun", tuple(attempts)
        )
        history.append(args.history, run)
    flaky_count = sum(v.outcome == FLAKY for v in judged)
    broken_count = sum(v.outcome == STABLE_FAIL for v in judged)
    print(f"\n{flaky_count} flaky, {broken_count} failing every time")
    return 1 if any(v.outcome == STABLE_FAIL for v in judged) else 0


def cmd_judge(args: argparse.Namespace) -> int:
    """The first report and the reports of its reruns (any format): flaky or broken, per test."""
    attempts = [r for n, path in enumerate(args.files, start=1) for r in parse(path, attempt=n)]
    judged = [v for v in flaky.verdicts(attempts) if v.failures]
    for v in judged:
        category = v.classification.category if v.classification else "-"
        print(f"{v.outcome:5} {v.failures}/{v.attempts} failed  {category:18} {v.test_id}")
    flaky_count = sum(v.outcome == FLAKY for v in judged)
    broken_count = sum(v.outcome == STABLE_FAIL for v in judged)
    print(f"\n{flaky_count} flaky, {broken_count} failing every time")
    return 1 if broken_count else 0


def cmd_record(args: argparse.Namespace) -> int:
    run = history.Run(
        args.run_id,
        args.commit,
        args.at or datetime.now(UTC).isoformat(),
        args.event,
        tuple(read_all(args.files)),
    )
    history.append(args.history, run)
    print(f"recorded {len(run.results)} results as run {args.run_id} in {args.history}")
    return 0


def cmd_flaky(args: argparse.Namespace) -> int:
    runs = history.load(args.history)
    by_test: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for run in runs:
        for r in run.results:
            by_test[r.test_id].append((run.commit, r.status))
    shown = 0
    for test, seen in sorted(by_test.items()):
        statuses = [s for _, s in seen][-args.last :]
        by_commit: dict[str, list[str]] = defaultdict(list)
        for commit, status in seen:
            by_commit[commit].append(status)
        rate = flaky.flip_rate(statuses)
        if flaky.mixed_on_one_commit(by_commit) or rate >= args.threshold:
            shown += 1
            print(f"flip rate {rate:.2f} over {len(statuses)} runs  {test}")
    print(f"\n{shown} flaky candidate(s) in {len(runs)} runs")
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    runs = history.load(args.history)
    if args.files:  # reports that are not recorded (yet) show as one more run, "now"
        now = datetime.now(UTC).isoformat()
        runs.append(history.Run("now", "working-tree", now, "manual", tuple(read_all(args.files))))
    data = summary.summarize(runs, window=args.window, threshold=args.threshold, last=args.last)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        dashboard.render(data, f"made {datetime.now(UTC):%Y-%m-%d %H:%M} UTC"), "utf-8"
    )
    print(f"{args.out}: {len(data.rows)} run(s), {len(data.flaky)} flaky candidate(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m qa")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("classify")
    p.add_argument("files", nargs="+", type=Path)
    p = sub.add_parser("rerun")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--times", type=int, default=3)
    p.add_argument("--out", type=Path, default=Path("reports/qa"))
    p.add_argument("--record", action="store_true")
    p.add_argument("--run-id", default="local")
    p.add_argument("--commit", default="unknown")
    p.add_argument("--history", type=Path, default=HISTORY)
    p = sub.add_parser("judge")
    p.add_argument("files", nargs="+", type=Path)
    p = sub.add_parser("record")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--run-id", default="local")
    p.add_argument("--commit", default="unknown")
    p.add_argument("--event", default="manual")
    p.add_argument("--at", default="", help="ISO time of the run, default now (to import old runs)")
    p.add_argument("--history", type=Path, default=HISTORY)
    p = sub.add_parser("flaky")
    p.add_argument("--history", type=Path, default=HISTORY)
    p.add_argument("--last", type=int, default=10)
    p.add_argument("--threshold", type=float, default=0.3)
    p = sub.add_parser("dashboard")
    p.add_argument("files", nargs="*", type=Path, help="reports to show as one more run, 'now'")
    p.add_argument("--history", type=Path, default=HISTORY)
    p.add_argument("--out", type=Path, default=Path("reports/qa/dashboard.html"))
    p.add_argument("--last", type=int, default=30, help="how many runs to draw")
    p.add_argument("--window", type=int, default=5, help="runs that count for the flaky rate")
    p.add_argument("--threshold", type=float, default=0.3)
    args = parser.parse_args(argv)
    return {
        "classify": cmd_classify,
        "rerun": cmd_rerun,
        "judge": cmd_judge,
        "record": cmd_record,
        "flaky": cmd_flaky,
        "dashboard": cmd_dashboard,
    }[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
