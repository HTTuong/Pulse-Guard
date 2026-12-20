"""The demo set-up (lesson 36/01): what it does a second time, and when it must refuse.

The run against a real backend and database was done by hand (docs/docker.md); these tests keep the
two rules that protect a person from a half-made ward, with a stand-in for the API.
"""

from pathlib import Path
from typing import Any

import pytest

from pulseguard.demo import BEDS, Api, make_bed

pytestmark = pytest.mark.meta


class FakeApi(Api):
    def __init__(self, known: list[str]) -> None:
        self.known = known
        self.calls: list[tuple[str, str]] = []

    def call(self, who: str, method: str, path: str, body: Any = None, ok: int = 200) -> Any:
        self.calls.append((method, path))
        if path.startswith("/devices?"):
            return {"items": [{"serial": s} for s in self.known], "next_cursor": None}
        if path == "/units":
            return [{"code": "W1", "beds": [{"id": "bed-1", "occupied": False}]}]
        if path == "/devices":
            return {"id": f"id-{body['serial']}", "credential": f"credential-of-{body['serial']}"}
        return {"id": "some-id"}


def test_a_bed_that_exists_with_its_credential_is_left_as_it_is(tmp_path: Path) -> None:
    bed = BEDS[0]
    (tmp_path / f"{bed.monitor}.credential").write_text("kept")
    api = FakeApi([bed.monitor])
    make_bed(api, bed, tmp_path)
    assert [c for c in api.calls if c[0] != "GET"] == []  # nothing was made again
    assert (tmp_path / f"{bed.monitor}.credential").read_text() == "kept"


def test_a_bed_that_exists_without_its_credential_stops_with_the_way_out(tmp_path: Path) -> None:
    api = FakeApi([BEDS[0].monitor])
    with pytest.raises(SystemExit, match="docker compose down -v"):
        make_bed(api, BEDS[0], tmp_path)


def test_a_new_bed_writes_the_monitors_credential_for_its_owner_only(tmp_path: Path) -> None:
    bed = BEDS[1]
    make_bed(FakeApi([]), bed, tmp_path)
    file = tmp_path / f"{bed.monitor}.credential"
    assert file.read_text() == f"credential-of-{bed.monitor}"
    assert file.stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / f"{BEDS[0].monitor}.credential").exists()
