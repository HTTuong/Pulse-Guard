"""Run a patient monitor by hand.

With the backend (d250): pairings come from it and readings are forwarded to it.

    export PULSEGUARD_MONITOR_CREDENTIAL=...   # printed once when the monitor was registered
    python -m pulseguard.monitor --serial SN-PM-0001 --backend http://127.0.0.1:8000 \\
        --buffer SN-PM-0001.sqlite3

Without it (d248): a fixed pairing table, readings kept in memory.

    python -m pulseguard.monitor --port 7600 --pair SN-PO-0001=pr-1

The credential is read from the environment, never from the command line, where `ps` would
show it to every user of the machine.
"""

import argparse
import asyncio
import contextlib
import os
import sys

from pulseguard.clock import SystemClock
from pulseguard.monitor.backend import BackendPairing, Forwarder, make_client
from pulseguard.monitor.buffer import MemoryBuffer, ReadingBuffer
from pulseguard.monitor.logs import configure_logging
from pulseguard.monitor.pairing import PairingSource, StaticPairing
from pulseguard.monitor.server import MonitorConfig, MonitorServer

CREDENTIAL_VARIABLE = "PULSEGUARD_MONITOR_CREDENTIAL"


async def serve(args: argparse.Namespace) -> None:
    clock = SystemClock()
    tasks: list[asyncio.Task[None]] = []
    pairing: PairingSource
    if args.backend:
        credential = os.environ.get(CREDENTIAL_VARIABLE, "")
        if not credential:
            sys.exit(f"{CREDENTIAL_VARIABLE} is not set")
        client = make_client(args.backend, credential)
        buffer: ReadingBuffer = ReadingBuffer(args.buffer or f"{args.serial}.sqlite3")
        backend_pairing = BackendPairing(client, args.serial)
        pairing = backend_pairing
        forwarder = Forwarder(client, args.serial, buffer, clock)
        tasks += [asyncio.create_task(backend_pairing.run()), asyncio.create_task(forwarder.run())]
    else:
        pairs = dict(item.split("=", 1) for item in args.pair)
        pairing = StaticPairing(pairs)
        buffer = ReadingBuffer(args.buffer) if args.buffer else MemoryBuffer()
    server = MonitorServer(clock, pairing, buffer, MonitorConfig(serial=args.serial))
    await server.start(args.host, args.port)
    try:
        await asyncio.Event().wait()  # until the process is stopped
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await server.stop()
        buffer.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="pulseguard.monitor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7600)
    parser.add_argument("--serial", default="MON-0001")
    parser.add_argument("--pair", action="append", default=[], metavar="SERIAL=PAIRING_ID")
    parser.add_argument("--backend", metavar="URL", help="forward to this backend")
    parser.add_argument("--buffer", metavar="FILE", help="SQLite file for the buffer")
    args = parser.parse_args()
    configure_logging()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(args))


if __name__ == "__main__":
    main()
