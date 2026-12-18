"""What one GET /overview costs the database (F-21, lesson 32/01).

Before the fix the overview asked the database about each patient one at a time: 354 statements for
50 patients, 7 for each one (docs/performance.md). The number of statements must not grow with the
number of patients, and the newest values must be the ones the per-patient function gives."""

from datetime import timedelta

import pytest
from sqlalchemy import event, select

from pulseguard.measurements.queries import current_values, current_values_many
from pulseguard.models import MonitoringSession
from tests.factories import reading
from tests.ingest.bed import equipped_bed
from tests.ward import NURSE_W1, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-VIEW-01", "REQ-VIEW-02")]


def statements_of_one_overview(ward: Ward) -> int:
    statements: list[str] = []

    def count(_c: object, _cur: object, statement: str, *_rest: object) -> None:
        statements.append(statement)

    event.listen(ward.engine, "before_cursor_execute", count)
    try:
        response = ward.client(NURSE_W1).get("/api/v1/overview")
    finally:
        event.remove(ward.engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    return len(statements)


def fill(ward: Ward, beds: range) -> None:
    ward.clock.current += timedelta(minutes=1)
    for number in beds:
        bed = equipped_bed(ward, number)
        now = ward.clock.now()
        sent = bed.send(
            [
                reading(f"SN-PO-{number:04d}", 1, now - timedelta(seconds=2), "PR", 70 + number),
                reading(f"SN-PO-{number:04d}", 2, now - timedelta(seconds=2), "SPO2", 90 + number),
            ]
        )
        assert sent.status_code == 200, sent.text


def test_the_number_of_statements_does_not_grow_with_the_number_of_patients(ward: Ward) -> None:
    fill(ward, range(1, 3))
    few = statements_of_one_overview(ward)
    fill(ward, range(3, 9))
    many = statements_of_one_overview(ward)
    assert many == few  # 2 patients and 8 patients: the same statements
    assert many <= 15


def test_the_newest_values_of_many_sessions_are_the_ones_asked_one_at_a_time(ward: Ward) -> None:
    fill(ward, range(1, 5))
    with ward.sessions() as db:
        ids = list(db.scalars(select(MonitoringSession.id)))
        many = current_values_many(db, ids)
        for session_id in ids:
            one = current_values(db, session_id)
            assert {p: m.id for p, m in many[session_id].items()} == {
                p: m.id for p, m in one.items()
            }
        assert current_values_many(db, []) == {}
