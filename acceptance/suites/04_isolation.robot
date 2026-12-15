*** Settings ***
Documentation     Many patients and many devices at the same time, and nothing of one reaches
...               another: not a reading, not an alarm, not a device, not a view. Between the
...               patients of one ward, between a patient and the next one to use her devices,
...               and between wards.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
Three patients are monitored at once and each has only her own readings and alarms
    [Documentation]    Anna has a pulse oximeter and a respiration sensor, Ben and Cleo a pulse
    ...    oximeter each; four sensors run in parallel for as long as a scenario needs. Anna's
    ...    SpO2 falls, Ben's pulse races, Cleo's are normal. Each session holds exactly its own
    ...    readings, with its own values, and only its own alarms; discharging one patient
    ...    leaves the others' data and alarms as they were.
    [Tags]    REQ-ACC-02    REQ-MEA-06    REQ-DEV-02    REQ-ALM-02    REQ-VIEW-01
    Anna Is Admitted With A Pulse Oximeter And A Respiration Sensor
    Ben Is Admitted With A Pulse Oximeter
    Cleo Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    The Patient Monitor Of Ben Is Switched On
    The Patient Monitor Of Cleo Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Start The Respiration Sensor Of Anna With Scenario normal    seconds=70
    Start Sensor With Scenario tachycardia For Ben
    Start Sensor With Scenario normal For Cleo    seconds=70
    # Each session has its own readings, as many as its sensors measured
    The Sensor Of Anna Should Finish
    The Sensor Of Ben Should Finish
    The Sensor Of Cleo Should Finish
    Anna Should Have 70 Stored Readings Of PR
    Anna Should Have 70 Stored Readings Of SPO2
    Anna Should Have 70 Stored Readings Of RR
    Ben Should Have 70 Stored Readings Of PR
    Ben Should Have 70 Stored Readings Of SPO2
    Ben Should Have 0 Stored Readings Of RR
    Cleo Should Have 70 Stored Readings Of PR
    Cleo Should Have 70 Stored Readings Of SPO2
    Cleo Should Have 0 Stored Readings Of RR
    Every Reading Of Anna Should Come From Her Sensors
    Every Reading Of Ben Should Come From Her Sensors
    Every Reading Of Cleo Should Come From Her Sensors
    # ... with her own values
    The Lowest SPO2 Reading Of Anna Should Be Below 92
    The Highest PR Reading Of Anna Should Be Below 111
    The Highest PR Reading Of Ben Should Be Above 130
    The Lowest SPO2 Reading Of Ben Should Be Above 93
    The Highest PR Reading Of Cleo Should Be Below 111
    The Lowest SPO2 Reading Of Cleo Should Be Above 93
    # ... and her own alarms, one per condition
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    Ben Should Have A PR_HIGH Alarm With HIGH Priority
    Anna Should Have Exactly 1 SPO2_LOW Alarms
    Anna Should Have Exactly 0 PR_HIGH Alarms
    Ben Should Have Exactly 1 PR_HIGH Alarms
    Ben Should Have Exactly 0 SPO2_LOW Alarms
    Cleo Should Have Exactly 0 SPO2_LOW Alarms
    Cleo Should Have Exactly 0 PR_HIGH Alarms
    # A discharge touches one patient only
    The Nurse Discharges Anna
    The SPO2_LOW Alarm Of Anna Should Be RESOLVED
    The PR_HIGH Alarm Of Ben Should Be ACTIVE
    Ben Should Be On The Central View
    Cleo Should Be On The Central View
    Anna Should Not Be On The Central View
    Ben Should Have 70 Stored Readings Of PR
    The Devices Of Ben Should Be ASSIGNED
    The Devices Of Cleo Should Be ASSIGNED

The next patient to use a device does not get what the last one measured
    [Documentation]    Anna is discharged and Ben is given the very same patient monitor and
    ...    sensor. What Anna's sensor measured stays in Anna's session and none of it appears in
    ...    Ben's; what it measures for Ben is in Ben's session and not in Anna's, which is
    ...    closed.
    [Tags]    REQ-MEA-06    REQ-DEV-02    REQ-DEV-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=15
    The Sensor Of Anna Should Finish
    Anna Should Have 15 Stored Readings Of PR
    The Nurse Discharges Anna
    The Devices Of Anna Should Be AVAILABLE
    Ben Takes Over The Devices Of Anna
    The Devices Of Ben Should Be ASSIGNED
    Ben Should Have 0 Stored Readings Of PR
    Start Sensor With Scenario normal For Ben    seconds=15
    The Sensor Of Ben Should Finish
    Ben Should Have 15 Stored Readings Of PR
    Anna Should Have 15 Stored Readings Of PR
    Every Reading Of Anna Should Be Measured During The Stay
    Every Reading Of Ben Should Be Measured During The Stay

The staff of another ward and the technician do not see the patients of this ward
    [Documentation]    A nurse of another ward, a technician and an admin are refused the
    ...    session, the readings and the alarms of a patient, and she is in none of their lists.
    [Tags]    REQ-ACC-02
    Another Ward Has A Nurse
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=10
    The Sensor Of Anna Should Finish
    Anna Should Have 10 Stored Readings Of PR
    The Nurse Of Another Ward Should Not See Anna
    The Technician Should Not See Anna
    The Admin Should Not See Anna
    Anna Should Be On The Central View
