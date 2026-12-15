"""The rules the database keeps by itself, on a real PostgreSQL (lesson 13/01).

Three things the other tests only touch from the API side: the rules in docs/database.md are the
constraints that exist (a renamed or dropped one is caught here), parallel writers on separate
connections are refused by the database itself, and a failure half way through a batch leaves
nothing behind."""

import re
import threading
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from pulseguard.clock import to_wire
from tests.factories import reading
from tests.ingest.bed import Bed, equipped_bed, later
from tests.ward import ADMIN, Ward

pytestmark = [
    pytest.mark.db,
    pytest.mark.rule(
        "REQ-SES-01", "REQ-SES-02", "REQ-DEV-02", "REQ-MEA-02", "REQ-MEA-03", "REQ-ALM-02"
    ),
]
DOC = Path(__file__).parents[2] / "docs" / "database.md"
PARALLEL = 8


def only_one(name: str) -> list[str]:
    """What a race on a unique rule must give: one writer in, all the others refused by `name`."""
    return sorted([name] * (PARALLEL - 1) + ["ok"])


def one_winner_among_exclusions(outcomes: list[str], name: str) -> None:
    """What a race on an EXCLUDE constraint must give: one writer in, and every other one refused,
    either by the constraint `name` or by a deadlock that PostgreSQL detects and breaks. Several
    inserts that conflict on an exclusion constraint wait for each other, so a cycle can form; it
    was seen once on CI (Python 3.13, 8 writers) as DeadlockDetected in place of the violation.
    Both ways leave the row of one writer and no overlap, which is the rule."""
    assert outcomes.count("ok") == 1, outcomes
    assert set(outcomes) - {"ok"} <= {name, "DeadlockDetected"}, outcomes


def rules_in_the_document() -> list[tuple[str, str]]:
    """(rule, constraint name) for each row of the table under 'Rules the database enforces'."""
    section = DOC.read_text().split("## Rules the database enforces")[1].split("\n## ")[0]
    rows = [line for line in section.splitlines() if line.startswith("| ") and "`" in line]
    return [(cells[0].strip(), match) for cells in (r.split("|")[1:-1] for r in rows)
            for match in re.findall(r"`([a-z0-9_]+)`", cells[1])]  # fmt: skip


def constraint_names(ward: Ward) -> set[str]:
    with ward.engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT conname FROM pg_constraint UNION "
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            )
        )
        return {str(row[0]) for row in rows}


def test_the_document_names_ten_rules_and_each_one_exists_in_the_database(ward: Ward) -> None:
    rules = rules_in_the_document()
    assert len(rules) >= 11, rules  # ten rows, one of which names two constraints
    missing = [(rule, name) for rule, name in rules if name not in constraint_names(ward)]
    assert missing == []


def test_every_named_constraint_of_the_schema_is_in_the_document_or_a_plain_key(
    ward: Ward,
) -> None:
    """A rule added by a migration without a line in docs/database.md is found here. Plain
    keys, the CHECKs on one column that PostgreSQL names itself (`*_check`: a sequence number
    of at least 1, a type from a list) and the indexes that only speed up reads are not rules."""
    documented = {name for _, name in rules_in_the_document()}
    with ward.engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT conname FROM pg_constraint WHERE connamespace = 'public'::regnamespace "
                "AND contype IN ('c', 'x') AND conname NOT LIKE '%\\_check'"
                "UNION SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
                "AND indexdef LIKE 'CREATE UNIQUE INDEX%' AND indexname NOT LIKE '%_key' "
                "AND indexname NOT LIKE '%_pkey' AND indexname NOT LIKE '%_pkc'"
            )
        )
        names = {str(row[0]) for row in rows}
    undocumented = names - documented
    assert undocumented <= ALLOWED_UNDOCUMENTED, sorted(undocumented - ALLOWED_UNDOCUMENTED)


# Constraints that are real but belong to a table whose rule is not one of the ten, each with
# the reason. The list may only get shorter: a constraint that gets a row in the document must
# leave it (the test below).
ALLOWED_UNDOCUMENTED: set[str] = {
    "bed_stay_order_ck",  # an interval that ends before it starts: shape, not a rule of use
    "assignment_order_ck",
    "session_closed_fields_ck",  # a closed session has who and when
    "device_retired_fields_ck",
    "device_status_event_reason_ck",
    "absolute_limit_order_ck",
    "alarm_kind_fields_ck",
}


def test_the_list_of_undocumented_constraints_has_no_constraint_that_is_documented() -> None:
    documented = {name for _, name in rules_in_the_document()}
    assert ALLOWED_UNDOCUMENTED & documented == set()


# ---- parallel writers on separate connections -------------------------------------------------


def race(ward: Ward, writer: Callable[[int], object]) -> list[str]:
    """Run `writer(n)` on PARALLEL connections released at the same instant. 'ok', or the name
    of the constraint that refused it, one entry per writer."""
    barrier = threading.Barrier(PARALLEL)
    outcomes: list[str] = [""] * PARALLEL

    def run(n: int) -> None:
        barrier.wait(timeout=10)
        try:
            writer(n)
            outcomes[n] = "ok"
        except (IntegrityError, DBAPIError) as error:
            diag = getattr(error.orig, "diag", None)
            outcomes[n] = str(getattr(diag, "constraint_name", None) or type(error.orig).__name__)

    threads = [threading.Thread(target=run, args=(n,)) for n in range(PARALLEL)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert "" not in outcomes, outcomes
    return outcomes


@pytest.fixture
def bed(ward: Ward) -> Bed:
    return equipped_bed(ward, 1)


def test_one_device_and_seq_is_stored_once_whoever_writes_it_when(ward: Ward, bed: Bed) -> None:
    device = bed.device_ids["SN-PO-0001"]

    def write(n: int) -> None:
        with ward.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO measurement (session_id, device_id, seq, parameter, value,"
                    " measured_at, received_at) VALUES (:s, :d, 1, 'PR', 70 + :n, now(), now())"
                ),
                {"s": bed.session, "d": device, "n": n},
            )

    outcomes = race(ward, write)
    assert sorted(outcomes) == only_one("measurement_device_seq_key")
    assert ward.scalar("SELECT count(*) FROM measurement") == 1


def insert_alarm(ward: Ward, session: str, code: str, device: str | None) -> None:
    with ward.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO alarm (session_id, kind, code, parameter, device_id, priority,"
                " started_at) VALUES (:s, :k, :c, :p, :d, 'MEDIUM', now())"
            ),
            {
                "s": session,
                "k": "TECHNICAL" if device else "PHYSIOLOGICAL",
                "c": code,
                "p": None if device else "PR",
                "d": device,
            },
        )


def test_one_unresolved_alarm_per_condition_whoever_raises_it_when(ward: Ward, bed: Bed) -> None:
    outcomes = race(ward, lambda _: insert_alarm(ward, bed.session, "PR_HIGH", None))
    assert sorted(outcomes) == only_one("alarm_one_open_per_condition_uq")
    assert ward.scalar("SELECT count(*) FROM alarm") == 1


def test_a_resolved_alarm_does_not_block_the_next_one_and_a_second_device_has_its_own(
    ward: Ward, bed: Bed
) -> None:
    """The index is partial (resolved ones are out of it) and since 0006 it includes the device
    (NULLS NOT DISTINCT, so two alarms without a device still collide)."""
    insert_alarm(ward, bed.session, "PR_HIGH", None)
    with ward.engine.begin() as connection:
        connection.execute(
            text("UPDATE alarm SET state = 'RESOLVED', resolved_at = now(), resolution = 'X'")
        )
    insert_alarm(ward, bed.session, "PR_HIGH", None)
    sensor, other = bed.device_ids["SN-PO-0001"], bed.device_ids["SN-RR-0001"]
    insert_alarm(ward, bed.session, "SENSOR_LOST", sensor)
    insert_alarm(ward, bed.session, "SENSOR_LOST", other)
    with pytest.raises(IntegrityError) as refused:
        insert_alarm(ward, bed.session, "SENSOR_LOST", sensor)
    assert refused.value.orig.diag.constraint_name == "alarm_one_open_per_condition_uq"  # type: ignore[union-attr]
    with pytest.raises(IntegrityError):
        insert_alarm(ward, bed.session, "PR_HIGH", None)


def test_a_patient_has_one_open_session_whoever_opens_it_when(ward: Ward) -> None:
    patient = ward.new_patient(1)

    def write(n: int) -> None:
        with ward.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO monitoring_session (patient_id, admitted_at, admitted_by)"
                    " VALUES (:p, now(), :u)"
                ),
                {"p": patient, "u": str(ADMIN.user_id)},
            )

    outcomes = race(ward, write)
    assert sorted(outcomes) == only_one("session_one_open_per_patient_uq")


def test_one_bed_holds_one_session_whoever_moves_in_when(ward: Ward) -> None:
    sessions: list[str] = []
    for number in range(1, PARALLEL + 1):
        with ward.engine.begin() as connection:
            sessions.append(
                str(
                    connection.execute(
                        text(
                            "INSERT INTO monitoring_session (patient_id, admitted_at, admitted_by)"
                            " VALUES (:p, now(), :u) RETURNING id"
                        ),
                        {"p": ward.new_patient(number), "u": str(ADMIN.user_id)},
                    ).scalar_one()
                )
            )
    bed_id = str(uuid.uuid4())
    with ward.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO bed (id, unit_id, label) SELECT :b, unit_id, 'RACE' FROM bed LIMIT 1"
            ),
            {"b": bed_id},
        )

    def write(n: int) -> None:
        with ward.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO bed_stay (session_id, bed_id, from_at, started_by)"
                    " VALUES (:s, :b, now(), :u)"
                ),
                {"s": sessions[n], "b": bed_id, "u": str(ADMIN.user_id)},
            )

    outcomes = race(ward, write)
    one_winner_among_exclusions(outcomes, "bed_stay_no_overlap_per_bed")
    assert ward.scalar("SELECT count(*) FROM bed_stay WHERE bed_id = :b", b=bed_id) == 1


# ---- one transaction: all of a batch or nothing -----------------------------------------------

BREAK = """
CREATE FUNCTION break_state() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'injected failure'; END $$ LANGUAGE plpgsql;
CREATE TRIGGER break_state BEFORE INSERT OR UPDATE ON alarm_engine_state
  FOR EACH ROW EXECUTE FUNCTION break_state();
"""
MEND = "DROP TRIGGER break_state ON alarm_engine_state; DROP FUNCTION break_state();"


def test_a_failure_after_the_readings_were_inserted_stores_none_of_them(
    ward: Ward, bed: Bed
) -> None:
    """The readings and the alarm engine's state go in one transaction (docs/database.md). The
    database is made to fail on the second write; nothing of the first may stay, and the same
    batch sent again is new, not a duplicate."""
    ward.clock.current += timedelta(minutes=1)
    batch = [reading("SN-PO-0001", seq, later(ward, -seq), "PR", 72) for seq in range(1, 4)]
    with ward.engine.begin() as connection:
        connection.execute(text(BREAK))
    try:
        client = ward.client(None)  # no contract hook: a 500 is not in the spec, by design
        client.event_hooks = {"request": [], "response": []}
        refused = client.post(
            "/api/v1/ingest/batches",
            json={"monitor": bed.monitor_serial, "sent_at": to_wire(ward.clock.now()),
                  "readings": batch},
            headers={"Authorization": f"Bearer {bed.credential}"},
        )  # fmt: skip
        assert refused.status_code == 500 and refused.json()["code"] == "INTERNAL"
        assert "injected" not in refused.text
        assert ward.scalar("SELECT count(*) FROM measurement") == 0
        assert ward.scalar("SELECT count(*) FROM alarm_engine_state") == 0
    finally:
        with ward.engine.begin() as connection:
            connection.execute(text(MEND))
    again = bed.send(batch)
    assert again.status_code == 200, again.text
    assert len(again.json()["stored"]) == 3 and again.json()["duplicates"] == []
    assert ward.scalar("SELECT count(*) FROM measurement") == 3
