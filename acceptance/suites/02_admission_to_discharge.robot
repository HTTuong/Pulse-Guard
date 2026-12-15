*** Settings ***
Documentation     A patient's stay from the front door to the back: admission, the devices paired
...               with the monitor, monitoring, discharge. Each step is checked twice: in what the
...               nurse's API says and in what the devices show of themselves.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
A patient is admitted, monitored and discharged, and everything is given back
    [Documentation]    The main line. Admission opens the session and assigns the devices;
    ...    the sensor is paired and its readings reach the central view and the history without
    ...    a gap; discharge closes the session, frees the devices and the bed, takes the patient
    ...    off the central view, and leaves the history readable.
    [Tags]    REQ-SES-01    REQ-SES-03    REQ-SES-05    REQ-DEV-03    REQ-DEV-05    REQ-VIEW-01
    ...    REQ-CON-05
    # Admission
    Anna Is Admitted With A Pulse Oximeter
    The Session Of Anna Should Be OPEN
    The Devices Of Anna Should Be ASSIGNED
    The Bed Of Anna Should Be OCCUPIED
    Anna Should Be On The Central View
    The Sensor Of Anna Should Be Shown As UNKNOWN

    # Pairing and monitoring
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=15
    The Sensor Of Anna Should Be Paired With Her Monitor
    The Sensor Of Anna Should Be Shown As CONNECTED
    The View Shows PR Of Anna Between 40 And 130
    The View Shows SPO2 Of Anna Between 92 And 100
    The Sensor Of Anna Should Finish
    Anna Should Have 15 Stored Readings Of PR
    Anna Should Have 15 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Sensor Of Anna Should Be Shown As LOST

    # Discharge
    The Nurse Discharges Anna
    The Session Of Anna Should Be CLOSED
    The Devices Of Anna Should Be AVAILABLE
    The Bed Of Anna Should Be FREE
    Anna Should Not Be On The Central View
    Anna Should Have 15 Stored Readings Of PR

A sensor that was assigned to nobody is not paired and none of its readings are taken
    [Documentation]    A sensor from somewhere else reaches the patient's monitor. The monitor
    ...    does not pair it and nothing it measured is in the patient's session.
    [Tags]    REQ-DEV-05    REQ-ACC-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=12
    An Unassigned Sensor Measures Next To Anna    seconds=12
    The Sensor Of Anna Should Finish
    The Unassigned Sensor Next To Anna Should Not Be Paired
    The Unassigned Sensor Next To Anna Should Be UNKNOWN
    Anna Should Have 12 Stored Readings Of PR
    Every Reading Of Anna Should Come From Her Sensors

A patient cannot be admitted twice and a bed cannot be shared
    [Documentation]    One open session for a patient, one session for a bed; a refused
    ...    admission changes nothing.
    [Tags]    REQ-SES-01    REQ-SES-02
    Anna Is Admitted With A Pulse Oximeter
    Admitting Anna Again Should Be Refused
    Another Patient Should Be Refused The Bed Of Anna
    The Session Of Anna Should Be OPEN
    The Bed Of Anna Should Be OCCUPIED
