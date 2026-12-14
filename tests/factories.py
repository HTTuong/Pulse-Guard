"""Builders of valid request bodies (d262). Each returns a fresh dict that passes every rule, so a
test names only what it is about: `reading(PO, 1, at, value=300.1)` is a reading whose value is
the one thing wrong. No database, no clock, no randomness: the same call gives the same body.

The units come from the rules the backend applies (`measurements/rules.py`), not from a copy of
them here, so a change of a unit in the rules cannot leave the factories sending the old one."""

from datetime import datetime

from pulseguard.clock import to_wire
from pulseguard.measurements.rules import UNITS


def reading(
    device: str,
    seq: int,
    at: datetime,
    parameter: str = "PR",
    value: object = 72,
    unit: str | None = None,
) -> dict[str, object]:
    """One reading of a batch. `unit` defaults to the right unit of `parameter`."""
    return {
        "device": device,
        "seq": seq,
        "parameter": parameter,
        "value": value,
        "unit": unit or UNITS.get(parameter, "?"),
        "measured_at": to_wire(at),
    }


def patient(number: int = 1, **changes: object) -> dict[str, object]:
    """A patient for POST /patients. Record numbers are TEST-nnnn, never a real-looking one
    (REQ-NFR-04); `number` makes them different for different patients."""
    body: dict[str, object] = {
        "mrn": f"TEST-{number:04d}",
        "given_name": "Aino",
        "family_name": "Example",
    }
    return body | changes


def device(serial: str, kind: str, **changes: object) -> dict[str, object]:
    """A device for POST /devices."""
    return {"serial": serial, "kind": kind} | changes
