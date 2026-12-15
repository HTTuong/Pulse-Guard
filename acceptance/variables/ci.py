"""Settings for the nightly run on GitHub: shared runners, so wider limits than local.py."""

import os

ADMIN_URL = os.environ["PULSEGUARD_TEST_ADMIN_URL"]  # no default: CI must say where the database is

SHOWN_TIMEOUT = 30
STORED_TIMEOUT = 40
ALARM_TIMEOUT = 150
