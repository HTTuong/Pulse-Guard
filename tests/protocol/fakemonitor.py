"""A monitor that does exactly what a test tells it to, and nothing else (d259).

The real monitor answers every reading, so a test of the sensor's resend, window and limit would
need a proxy that eats answers, and a proxy cannot keep the connection alive while it does. This
one can: it says HELLO ACK, PAIR and HEARTBEAT like the real one, and leaves the answers to a
function the test gives it (or to nobody). It writes down every frame it gets, with the time on
the event loop's monotonic clock and the number of the connection.
"""

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pulseguard.clock import to_wire
from pulseguard.protocol.codec import BadJson, decode_object
from pulseguard.protocol.framing import FrameDecoder, encode_frame
from tests.monitor.helpers import NOW

# What a test says about one MEASUREMENT: the frames to send back (none: no answer).
Answer = Callable[[int, dict[str, Any]], list[dict[str, Any]]]


@dataclass(frozen=True)
class Seen:
    t: float
    connection: int
    frame: dict[str, Any]


def say(**fields: Any) -> dict[str, Any]:
    """A frame of the monitor, with the common fields."""
    return {"v": 1, "sent_at": to_wire(NOW), **fields}


def ack(seq: int, status: str = "STORED") -> dict[str, Any]:
    return say(type="ACK", ack="MEASUREMENT", seq=seq, status=status)


def error(code: str, seq: int | None = None) -> dict[str, Any]:
    body = say(type="ERROR", code=code, detail="a test said so")
    if seq is not None:
        body["seq"] = seq
    return body


def ack_all(connection: int, frame: dict[str, Any]) -> list[dict[str, Any]]:
    return [ack(frame["seq"])]


class ScriptedMonitor:
    def __init__(
        self,
        answer: Answer | None = None,
        *,
        ack_hello: bool = True,
        mute: bool = False,
        pair_delay: Callable[[int], float] = lambda connection: 0.0,
        heartbeat_s: float = 0.1,
    ) -> None:
        self.answer, self.ack_hello, self.pair_delay = answer, ack_hello, pair_delay
        self.heartbeat_s, self.mute = heartbeat_s, mute
        self.seen: list[Seen] = []
        self.connections = 0
        self.pair_sent_at: dict[int, float] = {}
        self._writers: dict[int, asyncio.StreamWriter] = {}
        self._server: asyncio.Server | None = None

    async def start(self, port: int = 0) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", port)
        number: int = self._server.sockets[0].getsockname()[1]
        return number

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
        for number in list(self._writers):
            self.close(number)

    # ---- what a test can look at --------------------------------------------------------------

    def measurements(self, connection: int | None = None) -> list[Seen]:
        return [
            s
            for s in self.seen
            if s.frame.get("type") == "MEASUREMENT" and connection in (None, s.connection)
        ]

    def seqs(self, connection: int | None = None) -> list[int]:
        """The seq of every MEASUREMENT that arrived, in order of arrival, repeats included."""
        return [s.frame["seq"] for s in self.measurements(connection)]

    def first_seqs(self, connection: int | None = None) -> list[int]:
        """The same without repeats: the order in which each seq was first seen."""
        return list(dict.fromkeys(self.seqs(connection)))

    def times_of(self, seq: int) -> list[float]:
        return [s.t for s in self.measurements() if s.frame["seq"] == seq]

    # ---- what a test can make it do ------------------------------------------------------------

    async def send(self, connection: int, *frames: dict[str, Any]) -> None:
        await self.send_raw(connection, b"".join(encode_frame(f) for f in frames))

    async def send_raw(self, connection: int, data: bytes) -> None:
        writer = self._writers[connection]
        writer.write(data)
        await writer.drain()

    def close(self, connection: int) -> None:
        writer = self._writers.pop(connection, None)
        if writer is not None:
            writer.close()

    # ---- one connection -----------------------------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        number = self.connections
        self._writers[number] = writer
        loop = asyncio.get_running_loop()
        decoder = FrameDecoder()
        background: list[asyncio.Task[None]] = []
        try:
            while data := await reader.read(4096):
                frames, _ = decoder.feed(data)
                for raw in frames:
                    try:
                        frame = decode_object(raw)
                    except BadJson:
                        continue
                    self.seen.append(Seen(loop.time(), number, frame))
                    if frame.get("type") == "HELLO":
                        if self.mute:
                            continue  # accepted and listening, and it will never say a word
                        if not self.ack_hello:
                            return  # accepted, then dropped: the sensor never got its handshake
                        background.append(asyncio.create_task(self._welcome(number)))
                    elif frame.get("type") == "MEASUREMENT" and self.answer is not None:
                        replies = self.answer(number, frame)
                        if replies:
                            await self.send(number, *replies)
        except (ConnectionError, OSError):
            return
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            self.close(number)
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()

    async def _welcome(self, number: int) -> None:
        """HELLO ACK now, PAIR after `pair_delay`, then a HEARTBEAT every `heartbeat_s`."""
        await self.send(number, say(type="ACK", ack="HELLO", version=1, monitor="MON-FAKE"))
        await asyncio.sleep(self.pair_delay(number))
        self.pair_sent_at[number] = asyncio.get_running_loop().time()
        await self.send(number, say(type="PAIR", status="PAIRED", pairing="PAIRING-1"))
        with contextlib.suppress(ConnectionError, OSError, KeyError):
            while True:
                await asyncio.sleep(self.heartbeat_s)
                await self.send(number, say(type="HEARTBEAT", status="OK"))
