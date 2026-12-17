"""Print what a simulated sensor would send, one JSON message per line.

python -m pulseguard.simulator --scenario tachycardia --seed 1 --seconds 90
"""

import argparse
import asyncio
import json
from datetime import datetime

from pulseguard.clock import SystemClock, to_wire
from pulseguard.monitor.logs import configure_logging
from pulseguard.simulator import wire
from pulseguard.simulator.generator import Reading, SensorSimulator
from pulseguard.simulator.scenarios import SCENARIOS, scenario_named
from pulseguard.simulator.sensor import SensorClient
from pulseguard.simulator.seqstore import SeqStore


async def send_to_monitor(args: argparse.Namespace) -> None:
    """Real time, one measurement per second from now; reconnects when the monitor goes away."""
    host, port = args.connect.rsplit(":", 1)
    clock = SystemClock()
    store = SeqStore(args.state, args.device) if args.state else None
    first_seq = store.last_seq() + 1 if store else 1
    sim = SensorSimulator(
        args.device, args.device_type, scenario_named(args.scenario), args.seed, clock.now(),
        first_seq=first_seq,
    )  # fmt: skip
    ledger = open(args.ledger, "a", encoding="utf-8") if args.ledger else None  # noqa: SIM115

    def note(reading: Reading) -> None:
        """One line for each reading as it is measured: what this sensor made, for a check of
        what the backend stored against it (lesson 27/01). Flushed, so a killed sensor has it."""
        if ledger is None:
            return
        line = {"device": args.device, "seq": reading.seq, "parameter": reading.parameter,
                "value": reading.value, "measured_at": to_wire(reading.measured_at)}  # fmt: skip
        ledger.write(json.dumps(line, separators=(",", ":")) + "\n")
        ledger.flush()

    sensor = SensorClient(
        host, int(port), sim, clock, args.seed, ticks=args.seconds, seq_store=store,
        ledger=note if ledger else None,
    )  # fmt: skip
    task = asyncio.create_task(sensor.run())
    try:
        await sensor.wait_drained(args.seconds + 600)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if ledger:
            ledger.close()
    summary = {
        "connections": sensor.connections,
        "answers": dict(sensor.answers),
        "refused": sensor.refused,
        "dropped": sensor.outbox.dropped,
        "resent": sensor.outbox.resent,
    }
    print(json.dumps(summary, separators=(",", ":")))


def main() -> None:
    parser = argparse.ArgumentParser(prog="pulseguard.simulator")
    parser.add_argument("--scenario", default="normal", choices=sorted(SCENARIOS))
    parser.add_argument("--device", default="SN-PO-0001")
    parser.add_argument(
        "--device-type", default="PULSE_OXIMETER", choices=["PULSE_OXIMETER", "RESPIRATION"]
    )
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument(
        "--connect", metavar="HOST:PORT", help="send to a monitor instead of printing"
    )
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument(
        "--state",
        metavar="FILE",
        help="keep the last seq here, so a restart goes on from it (P-14); without it every run "
        "is a new sensor that starts at seq 1",
    )
    parser.add_argument(
        "--ledger",
        metavar="FILE",
        help="append one JSON line for every reading measured (device, seq, parameter, value, "
        "measured_at); a test compares it with what the backend stored",
    )
    parser.add_argument(
        "--start", default="2026-11-12T18:52:00+00:00", help="first moment, with an offset"
    )
    args = parser.parse_args()

    if args.connect:
        configure_logging()
        asyncio.run(send_to_monitor(args))
        return
    start = datetime.fromisoformat(args.start)
    sim = SensorSimulator(
        args.device, args.device_type, scenario_named(args.scenario), args.seed, start
    )
    print(
        json.dumps(
            wire.hello(sim.device, sim.device_type, sim.parameters, start), separators=(",", ":")
        )
    )
    for tick in sim.run(args.seconds):
        if not tick.signal:
            print(json.dumps(wire.heartbeat("NO_SIGNAL", tick.at), separators=(",", ":")))
        for reading in tick.readings:
            print(json.dumps(wire.measurement(sim.device, reading, tick.at), separators=(",", ":")))


if __name__ == "__main__":
    main()
