*** Settings ***
Documentation     The links between a sensor, its patient monitor and the backend are slowed,
...               silenced and cut on purpose, with Toxiproxy between the processes. Whatever
...               happens to a link, every reading is stored once, none is missing and they are
...               in the order they were measured. The design is docs/fault-injection.md and
...               the choice of resending is ADR-004. A TCP link cannot lose single packets, so
...               "packet loss" here is a link that stalls, ends or ends in the middle of an answer.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed

*** Test Cases ***
A slow answer from the monitor, shorter than the wait for it, changes nothing
    [Documentation]    FI-01. Every answer the monitor gives the sensor takes 0.4 s, while the
    ...    sensor waits 3 s for it. Each reading is stored once and nothing is sent twice.
    [Tags]    REQ-CON-02    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=30
    Some Readings Of Anna Are Already Stored
    Sensor Link Of Anna Lags 400 Ms For 15 Seconds
    The Sensor Of Anna Should Finish
    Anna Should Have 30 Stored Readings Of PR
    Anna Should Have 30 Stored Readings Of SPO2
    The Sensor Of Anna Should Not Have Sent Readings Again
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

A slow answer from the monitor, longer than the wait for it, makes the sensor send again and nothing is stored twice
    [Documentation]    FI-02. Answers take 4 s, the sensor waits 3 s and sends the same readings
    ...    again with the same numbers. The monitor answers 'duplicate' to the second copy.
    [Tags]    REQ-CON-02    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=30
    Some Readings Of Anna Are Already Stored
    Sensor Link Of Anna Lags 4000 Ms For 15 Seconds
    The Sensor Of Anna Should Finish
    Anna Should Have 30 Stored Readings Of PR
    Anna Should Have 30 Stored Readings Of SPO2
    The Sensor Of Anna Should Have Sent Readings Again
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

A silent link between the sensor and the monitor is given up on, and the sensor reconnects
    [Documentation]    FI-03. The connection stays open and nothing passes for 20 s. Both sides
    ...    give up after 15 s without a frame. The sensor waits, connects again and sends what
    ...    it kept: nothing is lost.
    [Tags]    REQ-CON-02    REQ-CON-04    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=40
    Some Readings Of Anna Are Already Stored
    The Sensor Link Of Anna Goes Silent For 20 Seconds
    The Sensor Of Anna Should Finish
    The Sensor Of Anna Should Have Reconnected
    The Sensor Of Anna Should Have Sent Readings Again
    The Sensor Of Anna Should Have Dropped No Reading
    Anna Should Have 40 Stored Readings Of PR
    Anna Should Have 40 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

A cut link between the sensor and the monitor is joined again by the sensor with no reading lost
    [Documentation]    FI-04. The cable is pulled for 20 s. The sensor keeps measuring, waits
    ...    1, 2, 4, 8 s between tries, and when the link is back sends what it kept in order. Nothing was waiting for an
    ...    answer at the moment of the cut, so nothing is sent a second time: the readings
    ...    measured during the cut are sent for the first time.
    [Tags]    REQ-CON-02    REQ-CON-04    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=40
    Some Readings Of Anna Are Already Stored
    The Sensor Link Of Anna Is Cut For 20 Seconds
    The Sensor Of Anna Should Finish
    The Sensor Of Anna Should Have Reconnected
    The Sensor Of Anna Should Have Dropped No Reading
    Anna Should Have 40 Stored Readings Of PR
    Anna Should Have 40 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

A slow backend link delays the readings and loses none
    [Documentation]    FI-05. Every answer of the backend takes 2 s for 20 s. The monitor's
    ...    buffer holds what has not been answered and all of it is stored in the end.
    [Tags]    REQ-CON-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=30
    Some Readings Of Anna Are Already Stored
    Backend Link Of Anna Lags 2000 Ms For 20 Seconds
    The Sensor Of Anna Should Finish
    Anna Should Have 30 Stored Readings Of PR
    Anna Should Have 30 Stored Readings Of SPO2
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

A silent link between the monitor and the backend is waited out with every reading kept
    [Documentation]    FI-06. For 25 s nothing gets through to the backend and the connection
    ...    stays open. The monitor's calls time out, it waits longer each time and keeps every
    ...    reading on disk; when the link is back they are all stored, once, in order.
    [Tags]    REQ-CON-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=35
    Some Readings Of Anna Are Already Stored
    The Backend Link Of Anna Goes Silent For 25 Seconds
    The Sensor Of Anna Should Finish
    Anna Should Have 35 Stored Readings Of PR
    Anna Should Have 35 Stored Readings Of SPO2
    The Monitor Of Anna Should Have Kept Its Readings
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

A cut link between the monitor and the backend is waited out with every reading kept
    [Documentation]    FI-07. The same, with the connection refused instead of silent.
    [Tags]    REQ-CON-03    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=35
    Some Readings Of Anna Are Already Stored
    The Backend Link Of Anna Is Cut For 25 Seconds
    The Sensor Of Anna Should Finish
    Anna Should Have 35 Stored Readings Of PR
    Anna Should Have 35 Stored Readings Of SPO2
    The Monitor Of Anna Should Have Kept Its Readings
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order

An answer of the backend lost on the way back makes the monitor send again and nothing is stored twice
    [Documentation]    FI-08. The backend stores each batch, but its answer is cut after 50
    ...    bytes for 15 s, so the monitor cannot know. It sends the same readings again; the
    ...    backend answers 'duplicate' and the monitor learns they are stored.
    [Tags]    REQ-CON-03    REQ-CON-02    REQ-NFR-03
    Anna Is Admitted With A Pulse Oximeter
    The Network Of Anna Can Be Disturbed
    The Patient Monitor Of Anna Is Switched On
    Start Sensor With Scenario normal For Anna    seconds=35
    Some Readings Of Anna Are Already Stored
    The Backend Answers To Anna Break Off For 15 Seconds
    The Sensor Of Anna Should Finish
    Anna Should Have 35 Stored Readings Of PR
    Anna Should Have 35 Stored Readings Of SPO2
    The Monitor Of Anna Should Have Been Told Of Duplicates
    No Reading Of Anna Should Be Lost
    The Stored Readings Of Anna Should Match What Was Sent
    The Readings Of Anna Should Be In Measured Order
