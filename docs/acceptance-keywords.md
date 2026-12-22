# Keywords of the acceptance suites

Written from the libraries in `acceptance/libraries/` (`python -m tests.acceptance_libraries.keyworddoc --write`); a test checks that this file is up to date. A patient is named in the test (`Anna`) and every keyword finds her bed, devices and processes by that name. `${...}` is a word of the test.

## Platform

Platform: start and stop the whole system for a suite, and look at it from outside.

| Keyword | What it does |
|---|---|
| `A Request Without A Token Should Be Refused` | A call to the path with no token gets 401 and a problem document, never data. |
| `Log What The Processes Said` | For a failed test: the last lines each process wrote, in the log file of the run. |
| `Start PulseGuard` | Make a new database, run the migrations and start the backend, with one unit W1 and an admin, a nurse and a technician. `admin_url` is the PostgreSQL server to use. With `database_proxy` the backend reaches the database through a link that a test can cut (lesson 26/01); the suite then needs Toxiproxy and is skipped without it. |
| `Stop PulseGuard` | Stop every process it started and drop the database. |
| `The API Should Say The Database Is Unavailable` | A nurse's request gets 503 with a problem document that names the cause and says when to try again, and shows no SQL, no address and no stack trace (F-18). |
| `The Backend Should Be Healthy` | The health answer says the backend and its database are both fine. |
| `The Health Check Should Say The Database Is Unreachable` | The health answer is 503 and says which part is down: what a container check sees. |

## WardLibrary

WardLibrary: what the staff of a ward do and see, in the words of the ward.

| Keyword | What it does |
|---|---|
| `${patient} Is Admitted With ${sensors}` | A nurse admits the patient to a free bed, with a patient monitor and the sensors named, for example `Anna Is Admitted With A Pulse Oximeter And A Respiration Sensor`, or `With No Sensors` for a patient monitor alone. The devices are registered by a technician and assigned to the session, as on the ward. |
| `${patient} Should Be On The Central View` | The central view lists the open sessions of the nurse's unit (REQ-VIEW-01). |
| `${patient} Should Have ${count} Stored Readings Of ${parameter}` | Waits for the monitor to forward them; the count must be exact, not at least. |
| `${patient} Should Not Be On The Central View` | A closed session is not shown as current (REQ-SES-03). |
| `${patient} Takes Over The Devices Of ${other}` | The other patient has been discharged, and her devices are free again. A nurse admits the new patient to a free bed and a technician assigns the same devices to the new session: the same patient monitor and the same sensors, a different patient. |
| `${who} Should Not See ${patient}` | Her session and her readings are refused (403) and she is in none of the lists. |
| `Admitting ${patient} Again Should Be Refused` | A patient has one open session at a time (REQ-SES-02), even if a free bed is offered. |
| `Another Patient Should Be Refused The Bed Of ${patient}` | One bed holds one session (REQ-SES-01). |
| `At Most ${count} Readings Of ${patient} Should Be Missing` | For a sensor that lost power: the readings it had not yet had answered may be gone, and no number is ever used twice (P-14). For every sensor of the patient, the numbers stored are all different and at most `count` of those up to the last are missing. |
| `Every Reading Of ${patient} Should Be Measured During The Stay` | No reading dated before the admission or after the discharge is in the session: a reading belongs to the session its sensor was assigned to when it was measured, never to the next patient (REQ-MEA-06). |
| `Every Reading Of ${patient} Should Come From Her Sensors` | Nothing in her session was measured by a device that is not hers (REQ-DEV-05). |
| `No Reading Of ${patient} Should Be Lost` | Every sensor of the patient: its readings are stored once each and its numbers run from 1 to the last one with no gap. |
| `The ${extreme} ${parameter} Reading Of ${patient} Should Be ${comparison} ${limit}` | The highest or the lowest stored value of a parameter of the patient is above or below the limit: `The Highest PR Reading Of Ben Should Be Above 130`. Readings of another patient cannot pass for hers, because her session holds only hers. |
| `The ${kind} Of ${patient} Is Moved To ${other}` | A nurse takes a sensor out of one open session and assigns it to another, while both patients stay admitted: `The Pulse Oximeter Of Anna Is Moved To Ben`. |
| `The Bed Of ${patient} Should Be ${occupancy}` | FREE or OCCUPIED, as the nurse sees it when she looks for a bed in the unit. |
| `The Central View Should Show No ${parameter} Of ${patient}` | Never measured, or not current: what the view shows before a new patient's sensor has measured anything. A value of the patient before would be a stale reading (REQ-VIEW-01). |
| `The Central View Should Show No Alarm For ${patient}` | No open alarm on the patient, nor beside any of her values. |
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

## AlarmLibrary

AlarmLibrary: the life of an alarm, and who may act on it.

| Keyword | What it does |
|---|---|
| `${patient} Should Have A ${code} Alarm With ${priority} Priority` | Waits for the alarm to exist with that priority. A medium alarm may become high, so it is the priority that is waited for. |
| `${patient} Should Have At Most ${count} ${code} Alarms` | For an alarm that depends on timing and is not a rule (F-19, F-36): it may be absent. |
| `${patient} Should Have Exactly ${count} ${code} Alarms` | One condition is one alarm, not one per reading (REQ-ALM-02). |
| `${patient} Should Have No Open Alarms` | Alarms of a closed session are never shown as current (REQ-ALM-08). |
| `${who} Acknowledges The ${code} Alarm Of ${patient}` | Nurses and physicians of the patient's unit may. |
| `${who} Is Refused Acknowledging The ${code} Alarm Of ${patient}` | Nobody logged in gets 401; everybody else who may not (another ward, a technician, an admin) gets 403. Nothing changes: the alarm is as it was. |
| `Acknowledging The ${code} Alarm Of ${patient} Again Should Be Refused` | A second acknowledgement is 409 ALARM_NOT_ACTIVE, and the first stays the one on record. |
| `Another Ward Has A Nurse` | A second unit, W2, with a nurse who works only there. |
| `History Of The ${code} Alarm Of ${patient} Should Be Consistent` | The changes follow one another from the first (ACTIVE) to the alarm's state now; each step is an allowed one, has a time that does not go back and a reason, and only an acknowledgement by a person names a user. |
| `Resolution Of The ${code} Alarm Of ${patient} Should Be ${resolution}` | Why it ended: ACKNOWLEDGED_AFTER_CLEAR, AUTO_RESOLVED, DATA_BACK, DISCHARGED or DEVICE_UNASSIGNED. |
| `The ${code} Alarm Of ${patient} Is Noted` | Remembers which alarm it is, so that later `Should Not Be New` can tell the same alarm from a new one raised for the same condition. |
| `The ${code} Alarm Of ${patient} Should Be ${condition}` | ACTIVE, ACKNOWLEDGED or RESOLVED. Waits, as the readings decide when a condition clears. |
| `The ${code} Alarm Of ${patient} Should End With The Return` | It ends 15 s after the first reading that came after the silence (REQ-ALM-05): 15 s of continuous data, not 15 s after anyone looked. |
| `The ${code} Alarm Of ${patient} Should Have Cleared` | The readings are back in range. A high alarm stays ACTIVE until a person says they saw it (it latches, REQ-ALM-04); a medium one resolves by itself. |
| `The ${code} Alarm Of ${patient} Should Not Be New` | The alarm has the same identity and the same start as when it was noted: it was not lost and raised again. |
| `The ${code} Alarm Of ${patient} Should Start With The Silence` | It is dated 15 s after the last reading that came before it (REQ-ALM-05), not when someone looked. `late=` is how much later than that the dating may be (a monitor's last call is not a reading). |
| `The ${code} Alarm Of ${patient} Was Acknowledged By ${who}` | The alarm and its history name the person who acknowledged it. |
| `The Number Of ${code} Alarms Of ${patient}` | For a suite that must accept more than one outcome (F-36), with the reason beside it. |
| `The Ward Has A Physician` | An admin makes a physician who works on unit W1, the unit of the patients. |

## FaultLibrary

FaultLibrary: the network between the devices and the backend, broken on purpose (23/01).

| Keyword | What it does |
|---|---|
| `${which} Link Of ${patient} Lags ${ms} Ms For ${seconds} Seconds` | What the receiver says back arrives late; what the sender says is not slowed. |
| `Some Readings Of ${patient} Are Already Stored` | The path works before anything is broken: at least three pulse readings are stored. |
| `The ${which} Link Of ${patient} Goes Silent For ${seconds} Seconds` | The connection stays open and nothing gets through in either direction. |
| `The ${which} Link Of ${patient} Is Cut For ${seconds} Seconds` | Every connection on the link is closed and a new one is refused, then it works again on the same address, as when a cable is pulled and put back. |
| `The Backend Answers To ${patient} Break Off For ${seconds} Seconds` | The backend gets and stores each batch, but its answer is closed after 50 bytes: the monitor cannot tell the batch was stored, as when an answer is lost on the way back. |
| `The Backend Is Switched On Again` | Starts it again on the same port and the same database, and waits until it answers. |
| `The Backend Loses Power` | Kills the backend process with no cleanup (SIGKILL), as when a container is killed or the power goes: whatever was not committed to the database is gone. |
| `The Backend Stays Down For ${seconds} Seconds` | A duration the test means, and a check that the backend really is down all that time. |
| `The Database Comes Back` | New connections are accepted again, on the same address. |
| `The Database Goes Down` | Every connection of the backend to PostgreSQL is closed and new ones are refused, as when the database server stops or its network goes. The PostgreSQL server itself is not touched; the suite must have been started with a database that can be cut. |
| `The Database Goes Silent` | Connections stay open and nothing passes either way: a database that hangs, not one that refuses. The backend cannot tell it from a slow one. |
| `The Database Stays Down For ${seconds} Seconds` | A duration the test means, and a check that the backend really cannot reach the database all that time (its health answer says so). |
| `The Monitor Of ${patient} Should Be Holding No Readings` | Everything it was given has been named by the backend: its buffer waits for nothing. |
| `The Monitor Of ${patient} Should Have Been Told 503` | What the backend said to the monitor's forward was 503 and its code, not 500. |
| `The Monitor Of ${patient} Should Have Been Told Of Duplicates` | The backend answered 'duplicate' for readings it already had: the batch was sent again after its first answer was lost. |
| `The Monitor Of ${patient} Should Have Kept Its Readings` | A forward failed, the monitor waited, and a later one got through. |
| `The Monitor Of ${patient} Should Hold ${count} Readings Or More` | In its buffer file, readings that no answer from the backend has named yet. |
| `The Network Of ${patient} Can Be Disturbed` | Puts Toxiproxy on the sensor link and the backend link of her bed. It comes before the monitor is switched on, because the monitor is told the proxy's address when it starts. |
| `The Readings Of ${patient} Should Be In Measured Order` | For each sensor, a higher number was measured at a later or equal time. |
| `The Sensor Of ${patient} Should Have Dropped No Reading` | After it ended: its outbox never overflowed, so it kept all it had not been answered. |
| `The Sensor Of ${patient} Should Have Reconnected` | It lost its connection, waited, and connected again: the simulator logged both. |
| `The Sensor Of ${patient} Should Have Sent Readings Again` | After it ended: it sent at least one reading a second time, because no answer came in time or the connection was lost with answers owed. |
| `The Sensor Of ${patient} Should Not Have Sent Readings Again` | After it ended: every reading went once, because every answer came in time. |
| `The System Is Left Alone For ${seconds} Seconds` | Nothing is done, so that what the last fault started can run its course: the waits of a retry, the time a monitor needs to deliver what it kept. A duration the test means. |

## ConsistencyLibrary

ConsistencyLibrary: what the sensors measured against what the backend stored (27/01).

| Keyword | What it does |
|---|---|
| `Every ${step}th Reading Of ${patient} Is Sent Again Changed` | Once more the readings of her sensors, but every n-th one with another value under the same seq: the situation of a sensor that started counting from 1 again (R-ORD-04). |
| `Every Changed Copy Should Have Been Refused As A Conflict` | The last replay: the unchanged readings are duplicates, and each changed one is refused with SEQ_CONFLICT; nothing is stored, nothing is accepted as the same. |
| `Every Replayed Reading Should Have Been Answered Duplicate` | The last replay: no reading stored, none refused, every one a duplicate. |
| `Everything Sent For ${patient} Is Sent Again ${times} Times` | Every reading her sensors measured goes to the backend again, `times` times, as the patient monitor would send it, and the answers are counted. |
| `The Numbers Of ${patient} Add Up And Are Written To The Log` | What the run says about repeats, in numbers: what her sensors measured, what the database holds, how often the monitor was told 'duplicate', how often it had to try again, and (if a replay was made) how the backend answered it. The numbers must add up: one row for each reading measured, each reading named stored at most once, and every reading named by some answer (stored or duplicate) so that the monitor's buffer could empty. They are also written to a file of the run. |
| `The Stored Readings Of ${patient} Should Match What Was Sent` | Waits until every reading her sensors measured is stored, then checks each against the database: present once, same parameter, same value, same measured time, and no stored reading that no sensor of hers measured. `missing=` is how many may be absent (a sensor that was killed loses what it had not yet been answered for). |
