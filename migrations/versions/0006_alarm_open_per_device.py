"""One open alarm per session, code and device, so two sensors can be lost at once.

d254 builds the technical alarms (REQ-ALM-05). The first index allowed one unresolved alarm per
session and code, which was right for physiological alarms and wrong for SENSOR_LOST: a session
has an oximeter and a respiration sensor, and both can be lost together. The device is now part
of the key. NULLS NOT DISTINCT keeps physiological alarms, which have no device, at one per
session and code (PostgreSQL 15 and later).

Revision: 0006
Previous: 0005
Created: 2026-12-03
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX alarm_one_open_per_condition_uq")
    op.execute(
        "CREATE UNIQUE INDEX alarm_one_open_per_condition_uq"
        " ON alarm (session_id, code, device_id) NULLS NOT DISTINCT WHERE state <> 'RESOLVED'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX alarm_one_open_per_condition_uq")
    op.execute(
        "CREATE UNIQUE INDEX alarm_one_open_per_condition_uq"
        " ON alarm (session_id, code) WHERE state <> 'RESOLVED'"
    )
