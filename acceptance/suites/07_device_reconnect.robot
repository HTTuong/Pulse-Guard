*** Settings ***
Documentation     A device goes away and comes back. Its technical alarm starts when 15 s of
...               silence is over and ends when 15 s of data is back, dated by the readings and
...               not by when someone looked; and what the device had measured before it went,
...               and what it measured meanwhile, is not lost. Rows FI-10 and FI-11 of
...               docs/fault-injection.md.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
A sensor that stops raises a sensor-lost alarm on time and ends it on time when it comes back
    [Documentation]    FI-10. The pulse oximeter measures for 20 s and stops. 15 s later its
    ...    alarm starts, dated by the last reading, and the ward sees it LOST. It is started
    ...    again and its numbers go on from where they were. 15 s of data later the alarm
    ...    ends by itself, dated by the first reading after the silence. No reading is lost.
    [Tags]    REQ-ALM-05    REQ-CON-04    REQ-CON-05    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=20
    The Sensor Of Anna Should Finish
    Anna Should Have A SENSOR_LOST Alarm With MEDIUM Priority
    The SENSOR_LOST Alarm Of Anna Should Start With The Silence
    The Sensor Of Anna Should Be Shown As LOST
    Start Sensor With Scenario normal For Anna    seconds=30
    The Sensor Of Anna Should Be Shown As CONNECTED
    The SENSOR_LOST Alarm Of Anna Should Be RESOLVED
    Resolution Of The SENSOR_LOST Alarm Of Anna Should Be DATA_BACK
    The SENSOR_LOST Alarm Of Anna Should End With The Return
    Anna Should Have Exactly 1 SENSOR_LOST Alarms
    The Sensor Of Anna Should Finish
    Anna Should Have 50 Stored Readings Of PR
    Anna Should Have 50 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    History Of The SENSOR_LOST Alarm Of Anna Should Be Consistent

A sensor that loses power and is started again goes on from its last number
    [Documentation]    FI-10, harder. The process is killed with no cleanup while it measures.
    ...    What it had measured but not had answered may be gone, nothing more, and the
    ...    numbers of the new run start after the old ones: none is used twice.
    [Tags]    REQ-ALM-05    REQ-CON-02    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=60
    Some Readings Of Anna Are Already Stored
    The Sensor Of Anna Loses Power
    Anna Should Have A SENSOR_LOST Alarm With MEDIUM Priority
    The SENSOR_LOST Alarm Of Anna Should Start With The Silence
    Start Sensor With Scenario normal For Anna    seconds=20
    The Sensor Of Anna Should Finish
    The SENSOR_LOST Alarm Of Anna Should Be RESOLVED
    Resolution Of The SENSOR_LOST Alarm Of Anna Should Be DATA_BACK
    At Most 2 Readings Of Anna Should Be Missing
    The Stored Readings Of Anna Should Match What Was Sent    missing=2
    History Of The SENSOR_LOST Alarm Of Anna Should Be Consistent

A patient monitor that loses power raises a high alarm and loses no reading when it is switched on again
    [Documentation]    FI-11. The monitor is killed while the sensor measures. The backend sees
    ...    no call for 15 s and raises MONITOR_LOST with high priority. The monitor starts
    ...    again with its buffer on disk, the sensor reconnects and sends what it kept. A high
    ...    alarm stays until a nurse has seen it, once its condition is over. Every reading
    ...    measured is stored once.
    [Tags]    REQ-ALM-04    REQ-ALM-05    REQ-CON-03    REQ-CON-04    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=70
    Some Readings Of Anna Are Already Stored
    The Patient Monitor Of Anna Loses Power
    Anna Should Have A MONITOR_LOST Alarm With HIGH Priority
    The MONITOR_LOST Alarm Of Anna Should Start With The Silence    late=6
    The Patient Monitor Of Anna Should Be Shown As LOST
    The Patient Monitor Of Anna Is Switched On
    The MONITOR_LOST Alarm Of Anna Should Have Cleared
    The MONITOR_LOST Alarm Of Anna Should Be ACTIVE
    The Nurse Acknowledges The MONITOR_LOST Alarm Of Anna
    The MONITOR_LOST Alarm Of Anna Should Be RESOLVED
    Resolution Of The MONITOR_LOST Alarm Of Anna Should Be ACKNOWLEDGED_AFTER_CLEAR
    The Sensor Of Anna Should Finish
    Anna Should Have 70 Stored Readings Of PR
    Anna Should Have 70 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    History Of The MONITOR_LOST Alarm Of Anna Should Be Consistent
