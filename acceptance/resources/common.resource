*** Settings ***
Documentation     What every suite shares: the settings of the environment, the libraries, and
...               how a suite starts and stops the system. A suite begins with
...               `Resource    ../resources/common.resource` and nothing else of this kind.
Variables         ${CURDIR}/../variables/%{PULSEGUARD_ENV=local}.py
Library           acceptance.libraries.Platform
Library           acceptance.libraries.WardLibrary
Library           acceptance.libraries.DeviceLibrary
Library           acceptance.libraries.MonitorLibrary
Library           acceptance.libraries.AlarmLibrary
Library           acceptance.libraries.FaultLibrary
Library           acceptance.libraries.ConsistencyLibrary

*** Variables ***
${DATABASE_CAN_BE_CUT}    ${FALSE}

*** Keywords ***
Start The System For This Suite
    [Documentation]    A suite that cuts the database says `${DATABASE_CAN_BE_CUT}    ${TRUE}`
    ...    in its own Variables section (lesson 26/01).
    Start PulseGuard    ${ADMIN_URL}    database_proxy=${DATABASE_CAN_BE_CUT}

Stop The System
    Stop PulseGuard

Show What The Processes Said If The Test Failed
    Run Keyword If Test Failed    Log What The Processes Said
