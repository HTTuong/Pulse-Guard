"""The readings a sensor keeps until the monitor has answered them (P-15, P-16, P-17, P-20).

No I/O and no clock of its own: `now` is passed in, so tests control time exactly.

A reading is UNSENT or WAITING (sent, no answer yet). It leaves the outbox on ACK or ERROR for
its seq, because an ERROR means refused for good. Nothing else removes it, except the limit.
"""

import random
from dataclasses import dataclass, field
from datetime import datetime

from pulseguard.simulator.generator import Reading

NOW_ALWAYS = float("-inf")  # a waiting reading to send again at once
MAX_WAIT_FACTOR = 4  # the wait for an answer doubles with each try, up to 4 times ack_s (F-31)
JITTER = 0.10


@dataclass
class Outbox:
    window: int = 50  # readings waiting for an answer at once (P-16)
    ack_s: float = 3.0  # wait this long for an answer, then send again (P-16)
    limit: int = 1200  # held readings; the oldest is dropped beyond it (P-17)
    seed: str = "0"  # seeds the jitter of the longer waits, so a test can predict them
    dropped: int = 0
    resent: int = 0
    # seq -> time it was last sent, or None while unsent. Insertion order is seq order.
    _sent_at: dict[int, float | None] = field(default_factory=dict)
    _readings: dict[int, Reading] = field(default_factory=dict)
    # seq -> how many times it was sent since it was added or the connection was lost, and how
    # long to wait for its answer after the last send (F-31).
    _tries: dict[int, int] = field(default_factory=dict)
    _wait: dict[int, float] = field(default_factory=dict)
    _random: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self._random = random.Random(f"{self.seed}:resend")

    def _wait_after(self, tries: int) -> float:
        """3 s after the first send (P-16), then 6 s, then 12 s, and 12 s for every try after that,
        with +-10 % of jitter from the second wait on. A reading that is only late is not helped
        by a copy, and every copy costs the link that made it late (F-31)."""
        factor = min(2 ** (tries - 1), MAX_WAIT_FACTOR)
        if tries == 1:
            return self.ack_s
        return float(self.ack_s * factor * (1 + self._random.uniform(-JITTER, JITTER)))

    def __len__(self) -> int:
        return len(self._readings)

    @property
    def waiting(self) -> int:
        return sum(1 for t in self._sent_at.values() if t is not None)

    def seqs(self) -> list[int]:
        return list(self._readings)

    def add(self, reading: Reading) -> None:
        if self._readings and reading.seq <= next(reversed(self._readings)):
            raise ValueError(f"seq {reading.seq} is not above the last one: a seq is never reused")
        self._readings[reading.seq] = reading
        self._sent_at[reading.seq] = None
        self._tries[reading.seq] = 0
        while len(self._readings) > self.limit:
            oldest = next(iter(self._readings))
            self._forget(oldest)
            self.dropped += 1

    def due(self, now: float) -> list[Reading]:
        """The readings to put on the wire now, oldest seq first.

        Waiting readings whose answer is overdue come first, then unsent ones while the window has
        room. A waiting reading is never sent twice in one call.
        """
        out: list[Reading] = []
        in_flight = 0
        for seq, sent in self._sent_at.items():
            if sent is None:
                continue
            in_flight += 1
            if sent + self._wait[seq] <= now:
                out.append(self._readings[seq])
                self._sent(seq, now)
                self.resent += 1
        for seq, sent in self._sent_at.items():
            if in_flight >= self.window:
                break
            if sent is None:
                out.append(self._readings[seq])
                self._sent(seq, now)
                in_flight += 1
        return out

    def _sent(self, seq: int, now: float) -> None:
        self._sent_at[seq] = now
        self._tries[seq] += 1
        self._wait[seq] = self._wait_after(self._tries[seq])

    def _forget(self, seq: int) -> None:
        del self._readings[seq], self._sent_at[seq], self._tries[seq]
        self._wait.pop(seq, None)

    def next_deadline(self) -> float | None:
        """When the oldest waiting reading becomes overdue; None when nothing is waiting."""
        times = [t + self._wait[seq] for seq, t in self._sent_at.items() if t is not None]
        return min(times) if times else None

    def answered(self, seq: int) -> bool:
        """An ACK or ERROR for `seq`. False for one that is not held (a late or repeated answer)."""
        if seq not in self._readings:
            return False
        self._forget(seq)
        return True

    def connection_lost(self) -> None:
        """Every waiting reading is sent again as soon as the next connection is ready (P-20)."""
        for seq, sent in self._sent_at.items():
            if sent is not None:
                self._sent_at[seq] = NOW_ALWAYS
                self._tries[seq] = 0  # a new connection: the waits start again at ack_s

    def discard_measured_from(self, at: datetime) -> int:
        """Drop readings measured at or after `at`: the sensor was unpaired by then (P-10)."""
        gone = [seq for seq, r in self._readings.items() if r.measured_at >= at]
        for seq in gone:
            self._forget(seq)
        return len(gone)
