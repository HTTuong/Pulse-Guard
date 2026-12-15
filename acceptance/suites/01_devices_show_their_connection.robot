*** Settings ***
Documentation     A patient monitor and a sensor show to the ward whether they are connected:
...               never reported, connected while they talk, lost when they stop (REQ-CON-05).
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
A monitor and its sensor are shown as connected while they run and as lost when they stop
    [Documentation]    UNKNOWN before they have ever reported, CONNECTED while they talk,
    ...    LOST when they stop; all of the sensor's readings are stored once, in order.
    [Tags]    REQ-CON-05    REQ-DEV-05
    Anna Is Admitted With A Pulse Oximeter
    The Patient Monitor Of Anna Should Be Shown As UNKNOWN
    The Sensor Of Anna Should Be Shown As UNKNOWN

    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=12
    The Sensor Of Anna Should Be Shown As CONNECTED
    The Sensor Of Anna Should Finish
    Anna Should Have 12 Stored Readings Of PR
    Anna Should Have 12 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Sensor Of Anna Should Be Shown As LOST

    The Patient Monitor Of Anna Loses Power
    The Patient Monitor Of Anna Should Be Shown As LOST
