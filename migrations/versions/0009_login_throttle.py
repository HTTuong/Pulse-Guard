"""Failed logins are counted per email and per address, so a guesser is slowed down (F-30).

One row per key ("email:<normalised email>" or "address:<client address>"). It is in the
database, not in memory, so that every backend process counts the same tries.

Revision: 0009
Previous: 0008
Created: 2026-12-23
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE login_throttle ("
        " key text PRIMARY KEY,"
        " failures integer NOT NULL CHECK (failures >= 0),"
        " last_failure_at timestamptz NOT NULL,"
        " blocked_until timestamptz)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE login_throttle")
