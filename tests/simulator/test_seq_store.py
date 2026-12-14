"""The stored last seq of a sensor (P-14): survives a restart, one device, never half written."""

import json
from pathlib import Path

import pytest

from pulseguard.simulator.seqstore import SeqStore

pytestmark = pytest.mark.rule("REQ-MEA-03")


def test_a_new_store_starts_before_seq_1(tmp_path: Path) -> None:
    assert SeqStore(tmp_path / "s.json", "SN-PO-0001").last_seq() == 0


def test_a_saved_seq_is_read_by_the_next_store_on_the_same_file(tmp_path: Path) -> None:
    SeqStore(tmp_path / "s.json", "SN-PO-0001").save(41)
    assert SeqStore(tmp_path / "s.json", "SN-PO-0001").last_seq() == 41


def test_a_store_never_goes_back(tmp_path: Path) -> None:
    store = SeqStore(tmp_path / "s.json", "SN-PO-0001")
    store.save(41)
    with pytest.raises(ValueError, match="P-14"):
        store.save(40)


def test_a_store_of_another_device_is_refused(tmp_path: Path) -> None:
    SeqStore(tmp_path / "s.json", "SN-PO-0001").save(5)
    with pytest.raises(ValueError, match="SN-PO-0001"):
        SeqStore(tmp_path / "s.json", "SN-PO-0002")


def test_the_file_is_replaced_whole_so_a_crash_leaves_the_old_or_the_new_value(
    tmp_path: Path,
) -> None:
    store = SeqStore(tmp_path / "s.json", "SN-PO-0001")
    store.save(7)
    assert json.loads((tmp_path / "s.json").read_text()) == {"device": "SN-PO-0001", "last_seq": 7}
    assert [p.name for p in tmp_path.iterdir()] == ["s.json"]  # no temporary file left behind
