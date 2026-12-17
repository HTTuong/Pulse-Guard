*** Settings ***
Documentation     The backend is killed while readings are arriving, with no warning and no
...               cleanup, and started again on the same database. What the monitors and
...               sensors kept is delivered, nothing is stored twice, and an alarm that was open
...               is still open, once. There is no container runtime here, so "kill the
...               container" is killing the process: the effect on the data is the same.
...               Row FI-12 of docs/fault-injection.md.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
The backend is killed while readings arrive and every reading is stored once when it is back
    [Documentation]    FI-12. A sensor measures for 45 s. The backend is killed after the first
    ...    readings and stays down for 15 s. The monitor keeps what it was given on disk and
    ...    sends it again with growing waits. When the backend is back every reading is
    ...    stored: none missing, none twice, in the order they were measured.
    [Tags]    REQ-CON-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=45
    Some Readings Of Anna Are Already Stored
    The Backend Loses Power
    The Backend Stays Down For 15 Seconds
    The Backend Is Switched On Again
    The Sensor Of Anna Should Finish
    Anna Should Have 45 Stored Readings Of PR
    Anna Should Have 45 Stored Readings Of SPO2
    The Monitor Of Anna Should Have Kept Its Readings
    The Sensor Of Anna Should Have Dropped No Reading
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

An alarm that was open when the backend was killed is still open, once, when it is back
    [Documentation]    FI-12. Anna's SpO2 falls and her high alarm is raised. The backend is
    ...    killed with that alarm open, while her sensor goes on measuring low, and started
    ...    again. She has one SpO2 alarm, not none and not two, the very one that was open before (same
    ...    identity and start, not a new one raised for the same condition), still ACTIVE, with a history
    ...    that makes sense; a nurse can acknowledge it and every reading is stored.
    [Tags]    REQ-ALM-01    REQ-ALM-02    REQ-ALM-03    REQ-CON-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    The SPO2_LOW Alarm Of Anna Is Noted
    The Backend Loses Power
    The Backend Stays Down For 10 Seconds
    The Backend Is Switched On Again
    The Sensor Of Anna Should Finish
    Anna Should Have 70 Stored Readings Of SPO2
    Anna Should Have Exactly 1 SPO2_LOW Alarms
    The SPO2_LOW Alarm Of Anna Should Not Be New
    The SPO2_LOW Alarm Of Anna Should Be ACTIVE
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    History Of The SPO2_LOW Alarm Of Anna Should Be Consistent
    The Nurse Acknowledges The SPO2_LOW Alarm Of Anna
    Anna Should Have Exactly 1 SPO2_LOW Alarms
