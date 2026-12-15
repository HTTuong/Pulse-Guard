*** Settings ***
Documentation     The system starts and answers. If this fails, no other suite is worth reading.
Resource          ../resources/common.resource
Suite Setup       Start The System For This Suite
Suite Teardown    Stop The System
Test Teardown     Show What The Processes Said If The Test Failed
Force Tags        smoke

*** Test Cases ***
The backend starts on a new database and says it is healthy
    [Documentation]    A new database, migrated and seeded with one unit, and a backend on it.
    [Tags]    meta
    The Backend Should Be Healthy

A request without a token is refused with a problem document
    [Documentation]    Nothing is shown to someone who has not logged in (REQ-ACC-01).
    [Tags]    REQ-ACC-01
    A Request Without A Token Should Be Refused    /overview
    A Request Without A Token Should Be Refused    /devices
    A Request Without A Token Should Be Refused    /alarms
