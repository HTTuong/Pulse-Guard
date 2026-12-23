# Exploratory testing of the central view (lesson 35/01)

Scripted tests check what somebody thought of in advance. An exploratory session looks for what nobody thought of: the tester has a **charter** (a goal and a time box, not a list of steps), uses the system, notices, and follows what looks odd. This file keeps the sessions: charter, what was done, what was seen, what was fixed.

- Date: 2026-12-20. Commit before the session: `cf2c7b0`.
- Tester: Claude, driving Chrome through Playwright scripts written during the session (one script per charter, run, read the output and screenshots, then decide the next step). A script is a way to hold the mouse; the screenshots and the notes below are what was seen. The one who decides what is wrong is the person who owns the product: findings the tester could not judge are **observations** (O-n) and are left for Tuong.
- Setup: the real system, as in the real browser suite (`tests/system/ui_world.py`): PostgreSQL 16, the backend, one patient monitor per bed, sensor simulators, and the built page served by `vite preview`. Four patients in W1 (B1, B2, B3, B5 in the data; the page calls the last one B4) and one in W2: B1 normal, B2 tachycardia, B3 desaturation with a respiration sensor that goes off, B5 normal with a hostile name. Users of every role.
- Not done by hand on purpose: the things the mocked suite does better (exactly 10 s of silence, a request that never answers).

## Charter 1: sign in and read the board as a nurse

*Explore the first minute of a nurse: the login, what the board says, whether a nurse can read it at a glance.*

| Seen | Result |
|---|---|
| A wrong password and an unknown email give the same sentence ("The email or the password is not right.") | As designed |
| After 75 s: B2 pulse 138 and B3 SpO2 88 raise HIGH alarms; the panel says "2 to acknowledge, 0 acknowledged"; W2's patient is not shown to a W1 nurse | Pass |
| In the card of B2 the missing respiration value ("--") is cut in two lines and the tile is taller than its neighbours | **F-34** |
| Serial numbers in the device list are cut at their hyphen ("SN-PM-" / "0001") | **F-34** |
| The browser console shows one 404 on every load | **F-35** (the icon of the page) |

## Charter 2: two nurses, one alarm; leave and come back

*Explore what happens when the page is older than the truth, and when the person leaves it.*

- Two browsers signed in as the same nurse. The first one acknowledges the B3 alarm. The second one, with its polling held back, then presses Acknowledge on the same alarm: the page says "This alarm is no longer active; the list has been refreshed." **O-2**: the sentence does not say that a colleague did it. With polling held the row stayed "active" because the refresh was held too; that part is the held polling, not the page. The two real browsers can meet this race only when one of them is held; the mocked test covers the 409 itself.
- Reload keeps the sign-in (the token is in `sessionStorage`, 257 characters, nothing in `localStorage`). Sign out removes it. A second tab of the same browser asks for a sign-in again: the token is per tab. The browser's Back button after signing out leaves the application (the page has one address and no history entries). All as the code says.
- Tab key only: Sign out, the links of the alarm rows and the patient names are reached in reading order, and the focus then leaves the page. No Acknowledge button was active at that moment, so the order around it was not seen. Not checked: a screen reader.

## Charter 3: hostile data and a small window

*Explore what the page does with a patient name it did not expect, and with a screen that is not a ward monitor.*

- The API refuses a given name of more than 100 characters with 400 (`VALIDATION_FAILED`, at most 100) and accepts one of 100. Good.
- The name `<b>Bold</b><img src=x onerror=window.__xss=1>ZZZZ...` is shown **as text**: no tag in the page, `window.__xss` stays undefined. Pass.
- The long unbroken name runs out of its card and widens the whole page: with four patients on a 1280 px window the page was 1631 px wide. **F-33**.
- On a 375 px window (a phone) the page scrolls sideways even with ordinary names: 564 px wide. The alarm row is a grid of fixed columns (5.5 + 14 rem + 7 rem + the button, about 530 px) with no rule for a narrow window. **F-32**.

## Charter 4: the backend stops while the page is open

*Explore the promise of REQ-VIEW-04: ten seconds without an answer.*

Backend stopped, the page left open, looked at every 4 s: "Updated 4 s ago", "8 s ago" with no banner and the value current; at 12 s the banner "No answer from the server for 12 s. The values below are not current." and the pulse marked "not current"; at 16 s the same, counting. After the backend was started again: updated 1 s ago, banner gone, still signed in, no sign-in asked. Pass.

What came after is **O-5**: all four beds got a HIGH alarm "Monitor lost · condition has ended" that has to be acknowledged one by one, although only the backend had been away. This is finding **F-19** again (no grace period after the backend's own gap), still waiting for Tuong's decision (`findings.md`).

## Charter 5: what each role sees

| Role | Header | Page |
|---|---|---|
| Nurse W1 | nurse W1 | 4 patients, Acknowledge buttons |
| Physician W1 | physician W1 | 4 patients, Acknowledge buttons |
| Nurse W2 | nurse W2 | 1 patient (W2's), no buttons because nothing is active |
| Technician | technician, "no unit" | "The central view is for nurses and physicians." No patient data |
| Admin | admin W1, W2 | the same page as the technician |

All as the requirements say (REQ-ACC-02). Not a defect, but worth saying: an administrator with two units gets the "no central view" page; it is what the PRD says.

## Findings

- **F-32** The page scrolls sideways on a window narrower than about 560 px. *Fixed:* the alarm row stacks under 760 px, the card grid uses `min(300px, 100%)`.
- **F-33** A long name without spaces runs out of its card and widens the page (1631 px on a 1280 px window). *Fixed:* names break anywhere (`overflow-wrap: anywhere`) in the cards and the alarm rows.
- **F-34** Serial numbers are split at the hyphen, the missing-value dashes are split into two lines and make the tiles uneven. *Fixed:* `white-space: nowrap` on the serial and on the value. Checked by eye on screenshots; no automated test.
- **F-35** Every page load made the browser ask for `/favicon.ico` and get 404. *Fixed:* an empty icon in `index.html`.
- Tests: `web/tests/mocked/layout.spec.ts` (4 tests). On the old CSS 3 fail and 1 passes: the 375 px, the 640 px and the card test fail; the 1280 px page-width case passes on old code and only guards the wide layout against a fix that breaks it. After the fix the mocked suite (19), the unit tests (37), the type check and the real suite (9) pass.

## Observations for Tuong (no change made)

- **O-2** (done 2026-12-23, lesson 37/06: the page says "A colleague has already acknowledged this alarm" or "This alarm has already ended", from the server's title) The 409 message says "This alarm is no longer active". It is true for an alarm that was resolved and for one a colleague acknowledged. For a nurse the second is the case worth knowing about ("acknowledged by a colleague").
- **O-3** (done 2026-12-23: the red badge counts active alarms only; acknowledged ones get a grey "N acknowledged" badge) After an alarm is acknowledged, the red badge "1 alarm" in the patient's card stays red, while the same alarm in the panel turns grey. The PRD does not say what the card shows.
- **O-4** (done 2026-12-23: the panel lists active alarms before acknowledged ones, and REQ-VIEW-02 says so; the paged `GET /alarms` keeps priority then start) The panel is sorted by priority and then by start time, oldest first (REQ-VIEW-02). So acknowledged alarms from before an event sit above new active alarms of the same priority: after the outage two acknowledged alarms came first and the four that needed action below them. With more alarms the active ones could be off the screen. The sentence in the PRD is followed; whether it is what a ward wants is a question for the PRD.
- **O-5** is F-19, see charter 4.

## What this session did not look at

Hover texts, the contrast of the colours, a screen reader, Firefox and Safari, a token that ends after 8 hours, touch, the trend charts beyond a look, and more than five patients. One session and one tester who had read the code: a second session by a person who has not would find other things.
