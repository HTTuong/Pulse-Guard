"""A PulseGuard for Locust to load (lessons 31/01 and 32/01).

    python -m perf.world --beds 50 --out /tmp/perf/world.json

It makes a database and starts the backend (the real processes of tests/system/harness.py),
admits one synthetic patient to each of `--beds` beds, gives every bed a pulse oximeter (PR and
SpO2) and a respiration sensor, starts the patient monitor of each bed, and writes the address, the
users, the monitors' ports and credentials and the sensors to `--out`. It then waits; end it with
Ctrl-C or SIGTERM and it removes its database. Synthetic data only.

`--monitors` is how many of the beds get a monitor process (default: all). Beds without one are
for the tests that talk to the backend as a monitor would (perf/locustfile.py, IngestUser).
"""

import argparse
import json
import signal
import sys
import tempfile
import time
from pathlib import Path

from sqlalchemy import create_engine, text

from tests.system.harness import PASSWORD, System


def build(beds: int, monitors: int, out: Path, admin_url: str, workers: int = 1) -> System:
    workdir = Path(tempfile.mkdtemp(prefix="pulseguard-perf-"))
    system = System(admin_url, workdir, ward_beds=beds, backend_workers=workers)
    system.up()
    # A nurse's overview of a ward must not be a different thing from the one under test, so the
    # patients are in one unit, as a real ward would be.
    described = []
    for number in range(1, beds + 1):
        sensors = {f"SN-PO-{number:04d}": "PULSE_OXIMETER", f"SN-RS-{number:04d}": "RESPIRATION"}
        bed = system.equipped_bed(number, sensors, given_name=f"Load{number}")
        if number <= monitors:
            system.monitor(bed).start()
        described.append(
            {
                "number": number,
                "session_id": bed.session_id,
                "monitor": bed.monitor,
                "monitor_port": bed.monitor_port,
                "credential": bed.credential,
                "monitored": number <= monitors,
                "sensors": [{"serial": s, "type": t} for s, t in bed.sensors.items()],
            }
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "base_url": system.base_url,
                "nurse": {"email": "nurse@example.com", "password": PASSWORD},
                "beds": described,
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    return system


def stored_summary(system: System) -> dict[str, float]:
    """What reached the database: readings stored, and how long each took from measured to stored
    (`received_at - measured_at`), the sensor-to-database delay a Locust client cannot see."""
    engine = create_engine(system.database_url)
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT count(*), "
                "coalesce(avg(extract(epoch FROM received_at - measured_at)), 0), "
                "coalesce(percentile_cont(0.95) WITHIN GROUP "
                "(ORDER BY extract(epoch FROM received_at - measured_at)), 0), "
                "coalesce(max(extract(epoch FROM received_at - measured_at)), 0), "
                "coalesce(extract(epoch FROM max(received_at) - min(received_at)), 0) "
                "FROM measurement"
            )
        ).one()
    engine.dispose()
    return {
        "stored": int(row[0]),
        "lag_mean_s": round(float(row[1]), 2),
        "lag_p95_s": round(float(row[2]), 2),
        "lag_max_s": round(float(row[3]), 2),
        "span_s": round(float(row[4]), 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--beds", type=int, default=50)
    parser.add_argument("--monitors", type=int, default=None)
    parser.add_argument("--workers", type=int, default=1, help="backend worker processes")
    parser.add_argument(
        "--out", type=Path, default=Path(tempfile.gettempdir()) / "pulseguard-perf" / "world.json"
    )
    parser.add_argument(
        "--admin-url",
        default="postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres",
    )
    args = parser.parse_args()
    monitors = args.beds if args.monitors is None else args.monitors
    system = build(args.beds, monitors, args.out, args.admin_url, args.workers)
    print(f"ready: {args.beds} beds, {monitors} monitors, {args.out}", flush=True)
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    try:
        while not stop:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        print("stored: " + json.dumps(stored_summary(system)), flush=True)
        system.down()
    sys.exit(0)


if __name__ == "__main__":
    main()
