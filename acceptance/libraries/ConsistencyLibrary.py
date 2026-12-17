"""ConsistencyLibrary: what the sensors measured against what the backend stored (27/01).

`The Stored Readings Of Anna Should Match What Was Sent` compares, reading by reading, the
ledger each of her sensors wrote as it measured with the rows of the database: every `seq` present
once, with the same parameter, value and time. The replay keywords send the same readings to the
backend again, as a monitor that did not hear an answer would, and say how each was answered: that
is how a test shows a repeat is harmless with numbers and not with a word.
"""

import json
from pathlib import Path
from typing import Any

from robot.api import logger
from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn

from acceptance.libraries import state, words
from pulseguard.simulator.generator import UNIT_OF
from tests.system import reconcile
from tests.system.reconcile import Entry, Report


def _variable(name: str) -> str | None:
    """A variable of the Robot run, or None outside one (as in the unit tests of the libraries)."""
    try:
        value = BuiltIn().get_variable_value(name)
    except Exception:  # noqa: BLE001 - RobotNotRunningError
        return None
    return None if value is None else str(value)


def _ledgers(patient: str) -> dict[str, dict[int, Entry]]:
    system = state.current()
    bed = state.bed_of(patient)
    made = {serial: reconcile.read_ledger(system.ledger_of(serial)) for serial in bed.sensors}
    return {serial: ledger for serial, ledger in made.items() if ledger}


def _reports(patient: str) -> list[Report]:
    system = state.current()
    ledgers = _ledgers(patient)
    assert ledgers, f"No sensor of {patient} has measured anything, so there is nothing to compare"
    return [
        reconcile.reconcile(serial, ledger, reconcile.read_stored(system.database_url, serial))
        for serial, ledger in ledgers.items()
    ]


@library(scope="GLOBAL", auto_keywords=False)
class ConsistencyLibrary:
    def __init__(self) -> None:
        self._replayed: dict[str, dict[str, int]] = {}  # patient -> how the backend answered

    @keyword("The Stored Readings Of ${patient} Should Match What Was Sent")
    def stored_readings_match(self, patient: str, missing: str = "0") -> None:
        """Waits until every reading her sensors measured is stored, then checks each against the
        database: present once, same parameter, same value, same measured time, and no stored
        reading that no sensor of hers measured. `missing=` is how many may be absent (a sensor
        that was killed loses what it had not yet been answered for)."""
        allowed = int(missing)
        seen: list[Report] = []

        def matches() -> tuple[bool, object]:
            seen[:] = _reports(patient)
            fine = all(
                not r.extra and not r.different and r.rows == r.stored and len(r.missing) <= allowed
                for r in seen
            )
            return fine, "; ".join(r.says() for r in seen)

        words.wait_for(
            matches,
            state.limit("STORED_TIMEOUT", 30),
            f"the stored readings of {patient} to match what her sensors measured",
        )
        for report in seen:
            logger.info(report.says())

    @keyword("Everything Sent For ${patient} Is Sent Again ${times} Times")
    def everything_is_sent_again(self, patient: str, times: str) -> None:
        """Every reading her sensors measured goes to the backend again, `times` times, as the
        patient monitor would send it, and the answers are counted."""
        self._send_again(patient, int(times), changed_every=0)

    @keyword("Every ${step}th Reading Of ${patient} Is Sent Again Changed")
    def every_nth_is_sent_changed(self, step: str, patient: str) -> None:
        """Once more the readings of her sensors, but every n-th one with another value under the
        same seq: the situation of a sensor that started counting from 1 again (R-ORD-04)."""
        self._send_again(patient, 1, changed_every=int(step))

    def _send_again(self, patient: str, times: int, changed_every: int) -> None:
        system = state.current()
        bed = state.bed_of(patient)
        total: dict[str, int] = {}
        for serial, ledger in _ledgers(patient).items():
            answers = reconcile.replay(
                system.base_url, bed.monitor, bed.credential, serial, ledger, UNIT_OF,
                times, changed_every,
            )  # fmt: skip
            for name, count in answers.items():
                total[name] = total.get(name, 0) + count
        self._replayed[patient] = total
        logger.info(f"the backend answered {total}")

    @keyword("Every Replayed Reading Should Have Been Answered Duplicate")
    def every_replayed_is_duplicate(self) -> None:
        """The last replay: no reading stored, none refused, every one a duplicate."""
        total = self._last()
        assert total.get("duplicates", 0) > 0, f"nothing was sent again: {total}"
        assert total == {"duplicates": total["duplicates"]}, (
            f"a repeat was not answered as a duplicate only: {total}"
        )

    @keyword("Every Changed Copy Should Have Been Refused As A Conflict")
    def every_changed_is_refused(self) -> None:
        """The last replay: the unchanged readings are duplicates, and each changed one is
        refused with SEQ_CONFLICT; nothing is stored, nothing is accepted as the same."""
        total = self._last()
        conflicts = total.get("refused:SEQ_CONFLICT", 0)
        assert conflicts > 0, f"no changed copy was refused as a conflict: {total}"
        assert set(total) <= {"duplicates", "refused:SEQ_CONFLICT"}, f"unexpected answers: {total}"

    @keyword("The Numbers Of ${patient} Add Up And Are Written To The Log")
    def the_numbers_are_logged(self, patient: str) -> None:
        """What the run says about repeats, in numbers: what her sensors measured, what the
        database holds, how often the monitor was told 'duplicate', how often it had to try
        again, and (if a replay was made) how the backend answered it. The numbers must add up:
        one row for each reading measured, each reading named stored at most once, and every
        reading named by some answer (stored or duplicate) so that the monitor's buffer could
        empty. They are also written to a file of the run."""
        system = state.current()
        bed = state.bed_of(patient)
        reports = _reports(patient)
        monitor = system.processes[f"monitor-{bed.monitor}"]
        forwarded = monitor.logged("forwarded")
        numbers: dict[str, Any] = {
            "measured": sum(r.sent for r in reports),
            "rows": sum(r.rows for r in reports),
            "distinct": sum(r.stored for r in reports),
            "batches_answered": len(forwarded),
            "answered_stored": sum(int(f.get("readings", 0)) for f in forwarded),
            "answered_duplicate": sum(int(f.get("duplicates", 0)) for f in forwarded),
            "forward_failures": len(monitor.logged("forward_failed")),
            "replay": self._replayed.get(patient, {}),
        }
        logger.info(json.dumps(numbers, indent=1))
        assert numbers["rows"] == numbers["distinct"] == numbers["measured"], numbers
        assert numbers["answered_stored"] <= numbers["rows"], (
            f"the monitor was told 'stored' more often than there are readings: {numbers}"
        )
        assert numbers["answered_stored"] + numbers["answered_duplicate"] >= numbers["rows"], (
            f"some readings were never named by an answer of the backend: {numbers}"
        )
        folder = _variable("${OUTPUT DIR}")
        name = _variable("${TEST NAME}") or patient
        if folder:
            slug = "-".join("".join(c if c.isalnum() else " " for c in name.lower()).split()[:6])
            Path(folder, f"idempotency-{slug}.json").write_text(
                json.dumps(numbers, indent=1) + "\n", "utf-8"
            )

    def _last(self) -> dict[str, int]:
        assert self._replayed, "nothing was sent again in this test"
        return list(self._replayed.values())[-1]
