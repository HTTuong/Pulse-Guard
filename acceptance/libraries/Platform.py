"""Platform: start and stop the whole system for a suite, and look at it from outside.

Keywords here are about the system as a whole. What happens to a patient is the WardLibrary
(who may do what), what a sensor does is the DeviceLibrary, what a patient monitor shows is the
MonitorLibrary.
"""

import tempfile
from pathlib import Path

import httpx
from robot.api import logger
from robot.api.deco import keyword, library

from acceptance.libraries import state
from tests.system.harness import System


@library(scope="GLOBAL", auto_keywords=False)
class Platform:
    ROBOT_LISTENER_API_VERSION = 3

    def __init__(self) -> None:
        self._workdir: tempfile.TemporaryDirectory[str] | None = None
        self.ROBOT_LIBRARY_LISTENER = self  # Robot calls start_test and end_test below

    def start_test(self, data: object, result: object) -> None:
        state.begin_test()

    def end_test(self, data: object, result: object) -> None:
        state.end_test()

    @keyword("Start PulseGuard")
    def start_pulseguard(self, admin_url: str) -> None:
        """Make a new database, run the migrations and start the backend, with one unit W1 and
        an admin, a nurse and a technician. `admin_url` is the PostgreSQL server to use."""
        self._workdir = tempfile.TemporaryDirectory(prefix="pulseguard-acceptance-")
        system = System(admin_url, Path(self._workdir.name))
        state.start(system)
        system.up()

    @keyword("Stop PulseGuard")
    def stop_pulseguard(self) -> None:
        """Stop every process it started and drop the database."""
        try:
            state.current().down()
        finally:
            state.stop()
            if self._workdir is not None:
                self._workdir.cleanup()
                self._workdir = None

    @keyword("Log What The Processes Said")
    def log_what_the_processes_said(self) -> None:
        """For a failed test: the last lines each process wrote, in the log file of the run."""
        for process in state.current().processes.values():
            logger.info(f"<pre>{process.tail()}</pre>", html=True)

    @keyword("The Backend Should Be Healthy")
    def the_backend_should_be_healthy(self) -> None:
        """The health answer says the backend and its database are both fine."""
        health = httpx.get(f"{state.current().base_url}/api/v1/health", timeout=5).json()
        assert (health["status"], health["database"]) == ("ok", "ok"), health

    @keyword("A Request Without A Token Should Be Refused")
    def a_request_without_a_token_should_be_refused(self, path: str) -> None:
        """A call to the path with no token gets 401 and a problem document, never data."""
        answer = httpx.get(f"{state.current().base_url}/api/v1{path}", timeout=5)
        assert answer.status_code == 401, f"{path}: {answer.status_code} {answer.text}"
        assert answer.headers["content-type"].startswith("application/problem+json")
