*** Settings ***
Documentation     The life of an alarm: raised by the readings, kept until a person has seen it,
...               resolved, and recorded in a history that leads to what it is now. And who may
...               act on it: nurses and physicians of the patient's unit, nobody else.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
A high alarm is raised once, stays after the condition clears, and a nurse resolves it
    [Documentation]    SpO2 falls to 88 and is high priority: one alarm, however many readings
    ...    are low. When the readings come back the alarm does not go away by itself, because a
    ...    high alarm latches until a person has seen it. The nurse's acknowledgement resolves
    ...    it, and its history says who, when and why.
    [Tags]    REQ-ALM-01    REQ-ALM-02    REQ-ALM-03    REQ-ALM-04
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    The SPO2_LOW Alarm Of Anna Should Be ACTIVE
    The Sensor Of Anna Should Finish
    Anna Should Have Exactly 1 SPO2_LOW Alarms
    Start Sensor With Scenario normal For Anna
    The SPO2_LOW Alarm Of Anna Should Have Cleared
    The SPO2_LOW Alarm Of Anna Should Be ACTIVE
    The Nurse Acknowledges The SPO2_LOW Alarm Of Anna
    The SPO2_LOW Alarm Of Anna Should Be RESOLVED
    Resolution Of The SPO2_LOW Alarm Of Anna Should Be ACKNOWLEDGED_AFTER_CLEAR
    The SPO2_LOW Alarm Of Anna Was Acknowledged By The Nurse
    History Of The SPO2_LOW Alarm Of Anna Should Be Consistent

A physician acknowledges an alarm that lasts, and the readings resolve it
    [Documentation]    Acknowledged while the condition lasts, the alarm is ACKNOWLEDGED, not
    ...    resolved; it is resolved when the readings come back, with no person in that last
    ...    step. It cannot be acknowledged twice.
    [Tags]    REQ-ALM-03    REQ-ALM-04
    The Ward Has A Physician
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario desaturation For Anna
    Anna Should Have A SPO2_LOW Alarm With HIGH Priority
    The Physician Acknowledges The SPO2_LOW Alarm Of Anna
    The SPO2_LOW Alarm Of Anna Should Be ACKNOWLEDGED
    Acknowledging The SPO2_LOW Alarm Of Anna Again Should Be Refused
    The Sensor Of Anna Should Finish
    Start Sensor With Scenario normal For Anna
    The SPO2_LOW Alarm Of Anna Should Be RESOLVED
    Resolution Of The SPO2_LOW Alarm Of Anna Should Be AUTO_RESOLVED
    The SPO2_LOW Alarm Of Anna Was Acknowledged By The Physician
    History Of The SPO2_LOW Alarm Of Anna Should Be Consistent

Only nurses and physicians of the unit acknowledge, and a discharge ends the alarm
    [Documentation]    A patient monitor that goes silent raises a high alarm. A nurse of
    ...    another ward, a technician, an admin and a caller with no login are all refused and
    ...    the alarm stays as it was. A nurse of the unit acknowledges. Discharge resolves what
    ...    is left, and the alarms of a closed session are never shown as current.
    [Tags]    REQ-ALM-03    REQ-ALM-05    REQ-ALM-08    REQ-ACC-03
    Another Ward Has A Nurse
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Is Switched On
    The Patient Monitor Of Anna Loses Power
    Anna Should Have A MONITOR_LOST Alarm With HIGH Priority
    The MONITOR_LOST Alarm Of Anna Should Be ACTIVE
    The Nurse Of Another Ward Is Refused Acknowledging The MONITOR_LOST Alarm Of Anna
    The Technician Is Refused Acknowledging The MONITOR_LOST Alarm Of Anna
    The Admin Is Refused Acknowledging The MONITOR_LOST Alarm Of Anna
    Nobody Is Refused Acknowledging The MONITOR_LOST Alarm Of Anna
    The MONITOR_LOST Alarm Of Anna Should Be ACTIVE
    The Nurse Acknowledges The MONITOR_LOST Alarm Of Anna
    The MONITOR_LOST Alarm Of Anna Should Be ACKNOWLEDGED
    The Nurse Discharges Anna
    The MONITOR_LOST Alarm Of Anna Should Be RESOLVED
    Resolution Of The MONITOR_LOST Alarm Of Anna Should Be DISCHARGED
    Anna Should Have No Open Alarms
    History Of The MONITOR_LOST Alarm Of Anna Should Be Consistent
