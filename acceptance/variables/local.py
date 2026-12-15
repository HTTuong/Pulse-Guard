"""Settings for a developer's computer. Same names as ci.py (a test checks that)."""

import os

# Where a throwaway database is made for each suite run. Needs a user who may create databases.
ADMIN_URL = os.environ.get(
    "PULSEGUARD_TEST_ADMIN_URL", "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres"
)

# How long to wait, in seconds, for what the processes do in real time. Waiting is always on a
# real signal (an answer, a state), never a fixed sleep; these are only the limits.
SHOWN_TIMEOUT = 15  # a device or monitor appears with its connection state on the central view
STORED_TIMEOUT = 20  # all the readings of a finished sensor are stored
ALARM_TIMEOUT = 90  # a scenario raises its alarm (the slowest ramps take 60 s, plus the debounce)
