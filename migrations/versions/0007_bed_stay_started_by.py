"""Record who put a patient in each bed, so a move says who moved them (REQ-SES-04).

d257 builds the move between beds. A move ends one bed stay and starts the next; the times were
already kept, the person was not. Every stay so far began with an admission, so the admitting
user fills the existing rows, and the column can be NOT NULL from the start.

Revision: 0007
Previous: 0006
Created: 2026-12-05
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE bed_stay ADD COLUMN started_by uuid REFERENCES app_user(id)")
    op.execute(
        "UPDATE bed_stay SET started_by = s.admitted_by"
        " FROM monitoring_session s WHERE s.id = bed_stay.session_id"
    )
    op.execute("ALTER TABLE bed_stay ALTER COLUMN started_by SET NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE bed_stay DROP COLUMN started_by")
