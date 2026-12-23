"""The watchdog remembers when it last ran, so a gap of the backend's own can be told (F-19).

After a database outage or a restart the backend holds no new readings for up to 30 s (a monitor
waits that long between tries, ADR-004), and the silence it sees is its own. One row: when the
last sweep ran, and until when silence is not raised. It is in the database, not in memory, so
that a second backend process, or a new one after a restart, knows the same thing.

Revision: 0008
Previous: 0007
Created: 2026-12-23
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE watchdog_state ("
        " id integer PRIMARY KEY CHECK (id = 1),"
        " last_sweep_at timestamptz NOT NULL,"
        " grace_until timestamptz)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE watchdog_state")
