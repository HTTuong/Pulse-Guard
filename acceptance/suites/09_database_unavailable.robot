*** Settings ***
Documentation     The database cannot be reached while readings are arriving. The backend is
...               up but cannot do its work: it must say so in a way a client can act on
...               (503 and a time to try again, not a 500 that looks like a bug), the patient
...               monitors must keep what they were given, and when the database is back every
...               reading is stored once, in order, with nothing lost. The database is made
...               unreachable on the link between the backend and PostgreSQL; the PostgreSQL
...               server itself is not stopped. Rows FI-13 and FI-14 of docs/fault-injection.md.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Variables ***
${DATABASE_CAN_BE_CUT}    ${TRUE}

*** Test Cases ***
A database that is down is told to clients as 503, the monitor keeps its readings, and all are stored when it is back
    [Documentation]    FI-13. The database refuses every connection for 20 s while a sensor
    ...    measures for 50 s. The API answers 503 DATABASE_UNAVAILABLE with a Retry-After (not
    ...    500), the health check says the database is unreachable, the monitor holds the
    ...    readings in its buffer and is told 503 on every try. When the database is back the
    ...    monitor's buffer empties and every reading is stored: none missing, none twice,
    ...    in measured order. The backend heard no heartbeat from the monitor for more than 15 s,
    ...    but the silence was the backend's own (the database was away), so no MONITOR_LOST is
    ...    raised: after a gap of its own the watchdog gives the devices a grace period (finding
    ...    F-19, option (a); F-36 had made this test accept an alarm or none). A SENSOR_LOST of a
    ...    sensor that kept talking to its monitor is not asserted here: it is held for the same
    ...    grace (tests/alarms/test_watchdog_grace.py).
    [Tags]    REQ-CON-03    REQ-ALM-05    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=50
    Some Readings Of Anna Are Already Stored
    The Database Goes Down
    The API Should Say The Database Is Unavailable
    The Health Check Should Say The Database Is Unreachable
    The Database Stays Down For 20 Seconds
    The Monitor Of Anna Should Hold 20 Readings Or More
    The Database Comes Back
    The Sensor Of Anna Should Finish
    Anna Should Have 50 Stored Readings Of PR
    Anna Should Have 50 Stored Readings Of SPO2
    The Monitor Of Anna Should Be Holding No Readings
    The Monitor Of Anna Should Have Been Told 503
    The Monitor Of Anna Should Have Kept Its Readings
    The Sensor Of Anna Should Have Dropped No Reading
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order
    The Backend Should Be Healthy
    Anna Should Have At Most 0 MONITOR_LOST Alarms

A database that hangs instead of refusing delays the monitor, but nothing is lost or stored twice
    [Documentation]    FI-14. Connections stay open and nothing passes for 20 s. The backend
    ...    cannot tell this from a slow database: requests wait, the monitor gives up on
    ...    each after 10 s and tries again later. When the database answers again, what was
    ...    waiting is stored (some of it a second time from the monitor's resend) and every reading
    ...    is stored once.
    [Tags]    REQ-CON-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=50
    Some Readings Of Anna Are Already Stored
    The Database Goes Silent
    The Database Stays Down For 20 Seconds
    The Monitor Of Anna Should Hold 20 Readings Or More
    The Database Comes Back
    The Sensor Of Anna Should Finish
    Anna Should Have 50 Stored Readings Of PR
    Anna Should Have 50 Stored Readings Of SPO2
    The Monitor Of Anna Should Be Holding No Readings
    The Sensor Of Anna Should Have Dropped No Reading
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order
    The Backend Should Be Healthy
