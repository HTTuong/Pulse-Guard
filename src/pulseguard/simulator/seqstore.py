"""Where a simulated sensor keeps its last seq, so a restart never reuses one (P-14, F-10).

A real sensor keeps it in flash. Here it is a small JSON file, replaced whole: written to a
temporary file, flushed to disk, then renamed over the old one, so after a crash the file holds
the old value or the new one, never half of either.

The sensor saves before the readings of a tick go into its outbox, so a seq is on disk before it
can be on the wire. A crash between the save and the send skips seqs; the monitor counts that as a
gap, which P-14 allows. Reusing one would not be allowed.
"""

import json
import os
from pathlib import Path


class SeqStore:
    def __init__(self, path: Path, device: str) -> None:
        self.path = Path(path)
        self.device = device
        self._last = 0
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("device") != device:
                raise ValueError(f"{self.path} belongs to {data.get('device')}, not {device}")
            self._last = int(data["last_seq"])

    def last_seq(self) -> int:
        return self._last

    def save(self, last_seq: int) -> None:
        if last_seq < self._last:
            raise ValueError(f"seq may not go back from {self._last} to {last_seq} (P-14)")
        temporary = self.path.with_name(self.path.name + ".tmp")
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump({"device": self.device, "last_seq": last_seq}, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, self.path)
        self._last = last_seq
