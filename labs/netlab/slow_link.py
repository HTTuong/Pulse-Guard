"""The slow-link run of docs/network-lab.md, section 2.4, as a command (F-31).

    python -m labs.netlab.slow_link --kbit 64 --sensors 20 --seconds 15

Holds the loopback to a speed, runs the sensors, and prints how many readings were stored, how
many were sent again and how many payload bytes crossed the link. Needs root, tcpdump and tc.
"""

import argparse
import time

from labs.netlab import shape
from labs.netlab.world import Lab


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kbit", type=int, default=64)
    parser.add_argument("--sensors", type=int, default=20)
    parser.add_argument("--seconds", type=int, default=15)
    args = parser.parse_args()
    with Lab() as lab:
        lab.start([f"SN-PO-{i + 1:04d}" for i in range(args.sensors)])
        with shape.rate_limit(args.kbit, queue_ms=50):
            lab.start_sensors(args.sensors, seconds=args.seconds)
            summaries = lab.wait_sensors()
        time.sleep(0.3)
        lab.stop()
        packets = lab.packets()
    stored = resent = 0
    for summary in summaries:
        answers = summary["answers"]
        stored += int(answers.get("STORED", 0)) if isinstance(answers, dict) else 0
        resent += int(str(summary["resent"]))
    payload = sum(len(p.payload) for p in packets)
    print(f"{args.kbit} kbit/s: stored {stored}, resent {resent}, payload {payload} B")


if __name__ == "__main__":
    main()
