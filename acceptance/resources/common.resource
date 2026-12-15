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

*** Keywords ***
Start The System For This Suite
    Start PulseGuard    ${ADMIN_URL}

Stop The System
    Stop PulseGuard

Show What The Processes Said If The Test Failed
    Run Keyword If Test Failed    Log What The Processes Said
