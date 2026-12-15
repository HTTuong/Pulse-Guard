"""The one running system the libraries share.

Robot makes one instance of each library, and a keyword of one library has to see what another
started (the sensor of a bed that the ward library admitted). They meet here. The system itself
is the `System` of the pytest system tests: how the processes are started and stopped is written
once, in tests/system/harness.py (ADR-003).
"""

from tests.system.harness import System

_current: System | None = None


def current() -> System:
    if _current is None:
        raise AssertionError("PulseGuard is not running: the suite setup is 'Start PulseGuard'")
    return _current


def start(system: System) -> None:
    global _current  # noqa: PLW0603 - one system per Robot run, by design
    _current = system


def stop() -> None:
    global _current  # noqa: PLW0603
    _current = None
