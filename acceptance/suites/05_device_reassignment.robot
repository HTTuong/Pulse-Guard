*** Settings ***
Documentation     A device that changes patient takes nothing of the first one with it: no
...               value of hers on the new patient's view, none of her readings in the new
...               session, and her alarm stays hers, ended, with nothing added to it.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
After a discharge the next patient sees none of the last one's values or alarms
    [Documentation]    Anna's SpO2 falls and she is discharged with a high alarm open. Ben is
    ...    given her patient monitor and sensor. Before his sensor has measured anything the
    ...    central view shows no value and no alarm for him; when it has, it shows his values,
    ...    and he has no alarm. Anna's alarm stays ended by the discharge, with nothing added.
    [Tags]    REQ-DEV-03    REQ-MEA-06    REQ-VIEW-01    REQ-ALM-08
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    The Sensor Of Anna Should Finish
    The Nurse Discharges Anna
    The SPO2_LOW Alarm Of Anna Should Be RESOLVED
    Resolution Of The SPO2_LOW Alarm Of Anna Should Be DISCHARGED
    Ben Takes Over The Devices Of Anna
    The Central View Should Show No SPO2 Of Ben
    The Central View Should Show No PR Of Ben
    The Central View Should Show No Alarm For Ben
    Ben Should Have No Open Alarms
    Start Sensor With Scenario normal For Ben    seconds=15
    The Sensor Of Ben Should Finish
    The View Shows SPO2 Of Ben Between 92 And 100
    Ben Should Have 15 Stored Readings Of SPO2
    Ben Should Have Exactly 0 SPO2_LOW Alarms
    The Central View Should Show No Alarm For Ben
    Anna Should Have 70 Stored Readings Of SPO2
    Anna Should Have Exactly 1 SPO2_LOW Alarms
    Resolution Of The SPO2_LOW Alarm Of Anna Should Be DISCHARGED
    History Of The SPO2_LOW Alarm Of Anna Should Be Consistent

A sensor moved to another patient leaves its alarms with the first one
    [Documentation]    Both patients stay admitted. Anna's pulse oximeter has raised a high
    ...    SpO2 alarm and, once silent, a sensor-lost alarm. It is taken out of her session and
    ...    assigned to Ben, who had a patient monitor and no sensor. The sensor-lost alarm ends,
    ...    because the device left; the SpO2 alarm stays Anna's and open, as a high alarm
    ...    does until a person sees it. Ben gets neither alarm, only his own values. His sensor must start within the 15 s a
    ...    silent device is allowed, or it would be Ben's own sensor-lost alarm.
    [Tags]    REQ-DEV-03    REQ-MEA-06    REQ-ALM-05    REQ-ALM-08
    Anna Is Admitted With A Pulse Oximeter
    Ben Is Admitted With No Sensors
    The Patient Monitor Of Anna Is Switched On
    The Patient Monitor Of Ben Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    The Sensor Of Anna Should Finish
    Anna Should Have A SENSOR_LOST Alarm With MEDIUM Priority
    The Pulse Oximeter Of Anna Is Moved To Ben
    The Central View Should Show No Alarm For Ben
    The Central View Should Show No SPO2 Of Ben
    Start Sensor With Scenario normal For Ben    seconds=15
    The SENSOR_LOST Alarm Of Anna Should Be RESOLVED
    Resolution Of The SENSOR_LOST Alarm Of Anna Should Be DEVICE_UNASSIGNED
    The SPO2_LOW Alarm Of Anna Should Be ACTIVE
    The Sensor Of Ben Should Finish
    The View Shows SPO2 Of Ben Between 92 And 100
    Ben Should Have Exactly 0 SPO2_LOW Alarms
    Ben Should Have Exactly 0 SENSOR_LOST Alarms
    Ben Should Have 15 Stored Readings Of SPO2
    Anna Should Have 70 Stored Readings Of SPO2
    Anna Should Have Exactly 1 SPO2_LOW Alarms
    The SPO2_LOW Alarm Of Anna Should Be ACTIVE
    History Of The SPO2_LOW Alarm Of Anna Should Be Consistent
    History Of The SENSOR_LOST Alarm Of Anna Should Be Consistent
