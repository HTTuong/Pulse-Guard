"""Command line of the lab.

python -m labs.netlab decode capture.pcap --port 7600     # what was said, packet by packet
python -m labs.netlab ss --port 7600                      # what the kernel knows now
python -m labs.netlab can                                  # which tools this machine allows
"""

import argparse
import sys
from pathlib import Path

from labs.netlab import shape, ss
from labs.netlab.pcap import frames, read_packets, retransmissions


def decode(path: Path, port: int) -> None:
    packets = read_packets(path)
    if not packets:
        sys.exit("no TCP packets in the capture")
    start = packets[0].time
    repeated = {id(p) for p in retransmissions(packets)}
    print("time      from>to          flags  bytes")
    for p in packets:
        mark = "  <- sent again" if id(p) in repeated else ""
        print(
            f"{p.time - start:8.3f}  {p.src[1]:>5}>{p.dst[1]:<5}    {p.flag_text:5}  "
            f"{len(p.payload):5}{mark}"
        )
    print("\nframes (P-01):")
    for moment, client, direction, message in frames(packets, port):
        what = message["type"] + (f" {message['ack']}" if "ack" in message else "")
        print(f"{moment - start:8.3f}  {client:>5}  {direction}  {what}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="labs.netlab")
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("decode")
    d.add_argument("pcap", type=Path)
    d.add_argument("--port", type=int, default=7600)
    s = sub.add_parser("ss")
    s.add_argument("--port", type=int, default=7600)
    sub.add_parser("can")
    args = parser.parse_args()
    if args.command == "decode":
        decode(args.pcap, args.port)
    elif args.command == "ss":
        for c in ss.connections(args.port):
            print(c)
    else:
        for name, why in (
            ("tbf (rate limit)", shape.tbf_missing()),
            ("iptables (loss)", shape.iptables_missing()),
            ("netem (delay, jitter)", shape.netem_missing()),
        ):
            print(f"{name:24} {'yes' if why is None else 'no: ' + why}")


if __name__ == "__main__":
    main()
