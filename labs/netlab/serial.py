"""A virtual serial port that leads to the monitor, made with socat.

Real sensors with a cable would talk over a serial line (UART), not over TCP. `socat` can stand
in for the cable: it creates a pseudo-terminal, `/tmp/.../ttyPG0`, that a program opens like
`/dev/ttyUSB0`, and copies every byte between it and the monitor's TCP port. The bytes are the
same frames of protocol.md; only the carrier differs. This is the bridge, not a serial protocol:
PulseGuard has no serial transport of its own, and a UART has no ACK or reconnect at the cable
level, which is why the protocol puts its own ACK and `seq` on top (P-15, P-16).
"""

import contextlib
import os
import select
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from pulseguard.protocol.framing import encode_frame


def socat_missing() -> str | None:
    return None if shutil.which("socat") else "socat is not installed (apt install socat)"


@contextlib.contextmanager
def bridge(port: int) -> Iterator[Path]:
    """Yield the path of a pseudo-terminal whose bytes go to 127.0.0.1:`port` and back."""
    directory = Path(tempfile.mkdtemp(prefix="netlab-serial-"))
    link = directory / "ttyPG0"
    process = subprocess.Popen(
        ["socat", f"pty,raw,echo=0,link={link}", f"tcp:127.0.0.1:{port}"],
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5
        while not link.exists():
            if time.monotonic() > deadline:
                raise TimeoutError("socat did not create the pseudo-terminal")
            time.sleep(0.05)
        yield link
    finally:
        process.terminate()
        process.wait(timeout=5)
        shutil.rmtree(directory, ignore_errors=True)


def exchange(link: Path, message: dict[str, object], *, wait: float = 1.0) -> bytes:
    """Write one frame to the port and return the bytes that come back within `wait` seconds."""
    descriptor = os.open(link, os.O_RDWR | os.O_NOCTTY)
    try:
        os.write(descriptor, encode_frame(message))
        received = b""
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            ready, _, _ = select.select([descriptor], [], [], 0.1)
            if ready:
                received += os.read(descriptor, 4096)
        return received
    finally:
        os.close(descriptor)
