*** Settings ***
Documentation     After faults, what the sensors measured and what the database holds are the
...               same, reading by reading, and a repeat does no harm. The ledger each sensor
...               writes as it measures is compared with the database for every seq: present
...               once, same parameter, same value, same time. The same readings are then sent
...               to the backend again and again, and the numbers say what it did with them.
...               Row FI-15 of docs/fault-injection.md, and the evidence for R-ORD-01,
...               R-ORD-04 and R-REC-01 in docs/risk-analysis.md.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Variables ***
${DATABASE_CAN_BE_CUT}    ${TRUE}

*** Test Cases ***
After five different faults in a row every reading is stored once and unchanged
    [Documentation]    FI-15. One sensor measures for 110 s while its sensor link is cut, its
    ...    backend link is cut, the answers of the backend are cut in two, the backend is
    ...    killed and the database is cut, each for 8 s with a pause between. What the sensor
    ...    wrote down is compared with the database: nothing missing, nothing extra, no seq
    ...    twice, no value or time different.
    [Tags]    REQ-CON-02    REQ-CON-03    REQ-MEA-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=110
    Some Readings Of Anna Are Already Stored
    The Sensor Link Of Anna Is Cut For 8 Seconds
    The System Is Left Alone For 6 Seconds
    The Backend Link Of Anna Is Cut For 8 Seconds
    The System Is Left Alone For 6 Seconds
    The Backend Answers To Anna Break Off For 8 Seconds
    The System Is Left Alone For 6 Seconds
    The Backend Loses Power
    The Backend Stays Down For 8 Seconds
    The Backend Is Switched On Again
    The System Is Left Alone For 6 Seconds
    The Database Goes Down
    The Database Stays Down For 8 Seconds
    The Database Comes Back
    The Sensor Of Anna Should Finish
    The Stored Readings Of Anna Should Match What Was Sent
    The Sensor Of Anna Should Have Dropped No Reading
    The Readings Of Anna Should Be In Measured Order
    The Numbers Of Anna Add Up And Are Written To The Log

Answers that were lost on the way back make the monitor send again, and the repeats are counted and harmless
    [Documentation]    FI-08 again, with numbers. The backend stores each batch but its answer
    ...    is closed after 50 bytes, for 15 s. The monitor sends the batches again and is told
    ...    'duplicate'. The database holds each reading once, equal to what the sensor measured,
    ...    and the log says how many repeats there were.
    [Tags]    REQ-CON-03    REQ-MEA-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=45
    Some Readings Of Anna Are Already Stored
    The Backend Answers To Anna Break Off For 15 Seconds
    The Sensor Of Anna Should Finish
    The Stored Readings Of Anna Should Match What Was Sent
    The Monitor Of Anna Should Have Been Told Of Duplicates
    The Numbers Of Anna Add Up And Are Written To The Log

The same readings sent again three times are all duplicates and change nothing
    [Documentation]    The experiment behind the claim that a repeat is harmless. A sensor
    ...    measures for 30 s. Everything it measured is sent to the backend three more times.
    ...    Every one is answered 'duplicate': none stored, none refused. The database has the
    ...    same rows as before, equal to what was measured.
    [Tags]    REQ-MEA-03    REQ-CON-02    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=30
    The Sensor Of Anna Should Finish
    Anna Should Have 30 Stored Readings Of PR
    Anna Should Have 30 Stored Readings Of SPO2
    The Stored Readings Of Anna Should Match What Was Sent
    Everything Sent For Anna Is Sent Again 3 Times
    Every Replayed Reading Should Have Been Answered Duplicate
    The Stored Readings Of Anna Should Match What Was Sent
    Anna Should Have 30 Stored Readings Of PR
    Anna Should Have 30 Stored Readings Of SPO2
    The Numbers Of Anna Add Up And Are Written To The Log

A reading sent again with another value is refused as a conflict and the stored value stays
    [Documentation]    The edge of idempotency (R-ORD-04). A sensor that started counting from 1
    ...    again sends other content under a seq that is taken. The backend does not store it
    ...    and does not answer 'duplicate' to it: it refuses it with SEQ_CONFLICT, and the stored
    ...    value is still the first one.
    [Tags]    REQ-MEA-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=30
    The Sensor Of Anna Should Finish
    The Stored Readings Of Anna Should Match What Was Sent
    Every 10th Reading Of Anna Is Sent Again Changed
    Every Changed Copy Should Have Been Refused As A Conflict
    The Stored Readings Of Anna Should Match What Was Sent
    The Numbers Of Anna Add Up And Are Written To The Log

A repeat of readings that raised an alarm raises no second alarm
    [Documentation]    The risk behind R-ORD-01: a reading stored twice could count twice in a
    ...    debounce timer or raise a second alarm. Anna's SpO2 falls and a high alarm is raised.
    ...    All her readings are sent again twice. She still has one SpO2 alarm, the very same one.
    [Tags]    REQ-ALM-01    REQ-ALM-02    REQ-MEA-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    The Sensor Of Anna Should Finish
    The Stored Readings Of Anna Should Match What Was Sent
    The SPO2_LOW Alarm Of Anna Is Noted
    Everything Sent For Anna Is Sent Again 2 Times
    Every Replayed Reading Should Have Been Answered Duplicate
    Anna Should Have Exactly 1 SPO2_LOW Alarms
    The SPO2_LOW Alarm Of Anna Should Not Be New
    The Stored Readings Of Anna Should Match What Was Sent
    The Numbers Of Anna Add Up And Are Written To The Log
