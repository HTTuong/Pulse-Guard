# Keywords of the acceptance suites

Written from the libraries in `acceptance/libraries/` (`python -m tests.acceptance_libraries.keyworddoc --write`); a test checks that this file is up to date. A patient is named in the test (`Anna`) and every keyword finds her bed, devices and processes by that name. `${...}` is a word of the test.

## Platform

Platform: start and stop the whole system for a suite, and look at it from outside.

| Keyword | What it does |
|---|---|
| `A Request Without A Token Should Be Refused` | A call to the path with no token gets 401 and a problem document, never data. |
| `Log What The Processes Said` | For a failed test: the last lines each process wrote, in the log file of the run. |
| `Start PulseGuard` | Make a new database, run the migrations and start the backend, with one unit W1 and an admin, a nurse and a technician. `admin_url` is the PostgreSQL server to use. |
| `Stop PulseGuard` | Stop every process it started and drop the database. |
| `The Backend Should Be Healthy` | The health answer says the backend and its database are both fine. |

## WardLibrary

WardLibrary: what the staff of a ward do and see, in the words of the ward.

| Keyword | What it does |
|---|---|
| `${patient} Is Admitted With ${sensors}` | A nurse admits the patient to a free bed, with a patient monitor and the sensors named, for example `Anna Is Admitted With A Pulse Oximeter And A Respiration Sensor`. The devices are registered by a technician and assigned to the session, as on the ward. |
| `${patient} Should Be On The Central View` | The central view lists the open sessions of the nurse's unit (REQ-VIEW-01). |
| `${patient} Should Have ${count} Stored Readings Of ${parameter}` | Waits for the monitor to forward them; the count must be exact, not at least. |
| `${patient} Should Not Be On The Central View` | A closed session is not shown as current (REQ-SES-03). |
| `Admitting ${patient} Again Should Be Refused` | A patient has one open session at a time (REQ-SES-02), even if a free bed is offered. |
| `Another Patient Should Be Refused The Bed Of ${patient}` | One bed holds one session (REQ-SES-01). |
| `Every Reading Of ${patient} Should Come From Her Sensors` | Nothing in her session was measured by a device that is not hers (REQ-DEV-05). |
| `No Reading Of ${patient} Should Be Lost` | Every sensor of the patient: its readings are stored once each and its numbers run from 1 to the last one with no gap. |
| `The Bed Of ${patient} Should Be ${occupancy}` | FREE or OCCUPIED, as the nurse sees it when she looks for a bed in the unit. |
| `The Devices Of ${patient} Should Be ${status}` | ASSIGNED while the session is open, AVAILABLE after the discharge. Every device of the patient (patient monitor and sensors) must have the status. |
| `The Nurse Discharges ${patient}` | Closes the session; its devices are unassigned and its open alarms resolved. |
| `The Session Of ${patient} Should Be ${status}` | OPEN or CLOSED. |
| `The View Shows ${parameter} Of ${patient} Between ${low} And ${high}` | Waits for a current value (not stale) of PR, SPO2 or RR, then checks its range. |

## DeviceLibrary

DeviceLibrary: the sensors. It runs the simulator the way a device would run.

| Keyword | What it does |
|---|---|
| `An Unassigned Sensor Measures Next To ${patient}` | A technician registers a pulse oximeter that is assigned to nobody, and it connects to the patient's monitor and measures, as a sensor from the next bed would. |
| `Start Sensor With Scenario ${scenario} For ${patient}` | Starts the pulse oximeter of the patient with a scenario: normal, tachycardia, desaturation or sensor_off. It runs as long as the scenario needs, or `seconds=`. |
| `Start The Respiration Sensor Of ${patient} With Scenario ${scenario}` | The same for the respiration sensor. |
| `The Respiration Sensor Of ${patient} Should Be Shown As ${state}` | The same for the respiration sensor. |
| `The Sensor Of ${patient} Loses Power` | Kills the pulse oximeter's process with no cleanup, as when a battery dies. |
| `The Sensor Of ${patient} Should Be Paired With Her Monitor` | The monitor told the sensor it is paired (the simulator logs `paired`). |
| `The Sensor Of ${patient} Should Be Shown As ${state}` | What the device list says of the pulse oximeter: CONNECTED, LOST or UNKNOWN (never reported). Waits up to SHOWN_TIMEOUT. |
| `The Sensor Of ${patient} Should Finish` | Waits until the simulator of the pulse oximeter has ended by itself, with success. |
| `The Unassigned Sensor Next To ${patient} Should Be ${connection}` | What the device list says of it: never reported (UNKNOWN), since nothing it sent was taken. |
| `The Unassigned Sensor Next To ${patient} Should Not Be Paired` | It reached the monitor (its HELLO was answered), the monitor told it NOT_PAIRED, and it was given the time a paired sensor needs for its readings without being paired. Such a sensor does not measure, so it never ends by itself: it is watched, not awaited. |

## MonitorLibrary

MonitorLibrary: the patient monitor of a bed, a real process that sensors talk to.

| Keyword | What it does |
|---|---|
| `The Patient Monitor Of ${patient} Is Switched Off` | Ends the process the way a service manager would (SIGTERM). |
| `The Patient Monitor Of ${patient} Is Switched On` | Starts the patient monitor and waits until the ward sees it CONNECTED. |
| `The Patient Monitor Of ${patient} Loses Power` | Kills the process with no cleanup (SIGKILL). |
| `The Patient Monitor Of ${patient} Should Be Shown As ${state}` | CONNECTED, LOST or UNKNOWN, as the device list of the ward shows it. |
