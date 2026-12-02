"""Status events from patient monitors, and who last reported a sensor's connection.

A monitor reports when a sensor is lost (the connection ended, or the probe has no signal) and
when it is back (d250; the names are those of architecture.md and openapi.yaml). Each event
carries an `event_seq` that the monitor never reuses, so a batch sent again stores nothing
twice. The event is kept, and the sensor's row in device_connection follows the newest event.

Revision: 0005
Previous: 0004
Created: 2026-11-27
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE device_connection ADD COLUMN reported_by uuid REFERENCES device(id)")
    op.execute(
        """
        CREATE TABLE device_status_event (
          monitor_id   uuid NOT NULL REFERENCES device(id),
          event_seq    bigint NOT NULL CHECK (event_seq >= 1),
          device_id    uuid NOT NULL REFERENCES device(id),
          type         text NOT NULL CHECK (type IN ('SENSOR_LOST', 'SENSOR_BACK')),
          reason       text CHECK (reason IN ('DISCONNECTED', 'NO_SIGNAL')),
          at           timestamptz NOT NULL,
          received_at  timestamptz NOT NULL,
          PRIMARY KEY (monitor_id, event_seq),
          CONSTRAINT device_status_event_reason_ck CHECK (type = 'SENSOR_LOST' OR reason IS NULL)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE device_status_event")
    op.execute("ALTER TABLE device_connection DROP COLUMN reported_by")
