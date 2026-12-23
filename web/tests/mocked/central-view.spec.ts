// The page against a scripted backend. Time is Playwright's clock, so "10 seconds without an answer"
// takes milliseconds, and the backend does exactly what the test says, including things a real one
// will not do on cue: go silent for exactly 10 s, answer 409 to an acknowledge that was fine a moment ago.

import { expect, test } from "@playwright/test";

import { alarm, mockApi, overviewOf, session, signedIn } from "../support/mock";

const staleVitals = [
  { parameter: "PR", value: 72, measured_at: "2026-12-18T09:59:30Z", stale: true, alarm_ids: [] },
  { parameter: "SPO2", value: 97, measured_at: "2026-12-18T10:00:00Z", stale: false, alarm_ids: [] },
  { parameter: "RR", value: null, measured_at: null, stale: false, alarm_ids: [] },
];

test.describe("values and silence (REQ-VIEW-01, REQ-VIEW-04)", () => {
  test("a value the server calls stale keeps showing, marked not current", async ({ page }) => {
    await signedIn(page);
    await mockApi(page, { overview: () => overviewOf(session("B1", { vitals: staleVitals })) });
    await page.goto("/");
    const pr = page.getByTestId("patient-card").getByTestId("vital-PR");
    await expect(pr).toHaveAttribute("data-state", "not-current");
    await expect(pr.getByTestId("value")).toHaveText("72");
    await expect(pr.getByTestId("why")).toHaveText("not current");
    await expect(page.getByTestId("vital-SPO2")).toHaveAttribute("data-state", "current");
    await expect(page.getByTestId("vital-RR")).toHaveAttribute("data-state", "never");
  });

  test("after 10 s without an answer every value is marked, and it recovers by itself", async ({ page }) => {
    await signedIn(page);
    await page.clock.install();
    let answering = true;
    await mockApi(page, { overview: () => (answering ? overviewOf(session("B1")) : "drop") });
    await page.goto("/");
    await expect(page.getByTestId("vital-PR")).toHaveAttribute("data-state", "current");

    answering = false;
    await page.clock.runFor(8_000);
    await expect(page.getByTestId("banner")).toHaveCount(0); // 8 s of silence is not yet 10 s
    await expect(page.getByTestId("vital-PR")).toHaveAttribute("data-state", "current");

    await page.clock.runFor(3_000);
    await expect(page.getByTestId("banner")).toContainText("No answer from the server");
    for (const parameter of ["PR", "SPO2"]) {
      await expect(page.getByTestId(`vital-${parameter}`)).toHaveAttribute("data-state", "not-current");
    }
    await expect(page.getByTestId("vital-PR").getByTestId("value")).toHaveText("72"); // not hidden, not live

    answering = true;
    await page.clock.runFor(3_000);
    await expect(page.getByTestId("banner")).toHaveCount(0);
    await expect(page.getByTestId("vital-PR")).toHaveAttribute("data-state", "current");
  });

  test("a request that never answers is cancelled after 5 s and the poll goes on", async ({ page }) => {
    await signedIn(page);
    await page.clock.install();
    let mode: "ok" | "hang" = "ok";
    const state = await mockApi(page, { overview: () => (mode === "ok" ? overviewOf(session("B1")) : "hang") });
    await page.goto("/");
    await expect(page.getByTestId("patient-card")).toBeVisible();

    const before = state.calls.overview;
    mode = "hang";
    await page.clock.runFor(2_100); // the next poll starts, and hangs
    await expect.poll(() => state.calls.overview).toBe(before + 1);
    await page.clock.runFor(5_100); // 5 s without an answer: the page cancels it
    await page.clock.runFor(2_100); // and the poll after it starts
    await expect.poll(() => state.calls.overview).toBeGreaterThan(before + 1);
  });

  test("an error from the server (500) is treated as silence, not as new data", async ({ page }) => {
    await signedIn(page);
    await page.clock.install();
    let broken = false;
    await mockApi(page, { overview: () => (broken ? { status: 500 } : overviewOf(session("B1"))) });
    await page.goto("/");
    await expect(page.getByTestId("vital-PR")).toHaveAttribute("data-state", "current");
    broken = true;
    await page.clock.runFor(11_000);
    await expect(page.getByTestId("banner")).toBeVisible();
    await expect(page.getByTestId("vital-PR")).toHaveAttribute("data-state", "not-current");
  });
});

test.describe("who is in (REQ-ACC-02)", () => {
  test("a 401 ends the session and shows the sign-in page with the reason", async ({ page }) => {
    await signedIn(page);
    await mockApi(page, { overview: () => ({ status: 401 }) });
    await page.goto("/");
    await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
    await expect(page.getByRole("status")).toContainText("sign-in has ended");
  });

  test("a technician is told there is nothing here, and the page does not poll", async ({ page }) => {
    await signedIn(page);
    const state = await mockApi(page, { role: "TECHNICIAN" });
    await page.goto("/");
    await expect(page.getByTestId("no-access")).toBeVisible();
    await expect(page.getByTestId("patient-card")).toHaveCount(0);
    expect(state.calls.overview).toBe(0);
  });

  test("a 403 from the server is shown as no access even for a role the page lets in", async ({ page }) => {
    await signedIn(page);
    await mockApi(page, { overview: () => ({ status: 403 }) });
    await page.goto("/");
    await expect(page.getByTestId("no-access")).toBeVisible();
  });

  test("signing in through the form shows the patients", async ({ page }) => {
    await mockApi(page);
    await page.goto("/");
    await page.getByLabel("Email").fill("nurse@example.com");
    await page.getByLabel("Password").fill("anything");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByTestId("role")).toHaveText("nurse");
    await expect(page.getByTestId("patient-card")).toHaveCount(1);
  });
});

test.describe("alarms (REQ-ALM-03, REQ-ALM-04)", () => {
  test("alarms are listed by priority then start time (REQ-VIEW-02), and an acknowledged one has no button", async ({ page }) => {
    await signedIn(page);
    const sessions = [
      session("B1", {
        open_alarms: [
          alarm({ id: "a-ack", priority: "HIGH", state: "ACKNOWLEDGED", code: "SPO2_LOW" }),
          alarm({ id: "a-med", priority: "MEDIUM", started_at: "2026-12-18T10:01:00Z" }),
        ],
      }),
      session("B2", { open_alarms: [alarm({ id: "a-high", priority: "HIGH", code: "SPO2_LOW" })] }),
    ];
    await mockApi(page, { overview: () => overviewOf(...sessions) });
    await page.goto("/");
    const rows = page.getByTestId("alarm-row");
    await expect(rows).toHaveCount(3);
    // What needs a person comes first (O-4): the active HIGH, then the active MEDIUM, then the
    // acknowledged HIGH, which has no button.
    await expect(rows.nth(0)).toHaveAttribute("data-priority", "HIGH");
    await expect(rows.nth(0)).toHaveAttribute("data-state", "ACTIVE");
    await expect(rows.nth(1)).toHaveAttribute("data-priority", "MEDIUM");
    await expect(rows.nth(2)).toHaveAttribute("data-state", "ACKNOWLEDGED");
    await expect(rows.nth(2).getByTestId("acknowledge")).toHaveCount(0);
    // O-3: the card of B1 has one active alarm (red) and one acknowledged (grey)
    const b1 = page.locator('[data-testid="patient-card"][data-bed="B1"]');
    await expect(b1.getByTestId("alarm-count")).toHaveText("1 alarm");
    await expect(b1.getByTestId("alarm-count-acknowledged")).toHaveText("1 acknowledged");
    const b2 = page.locator('[data-testid="patient-card"][data-bed="B2"]');
    await expect(b2.getByTestId("alarm-count-acknowledged")).toHaveCount(0);
    await expect(page.getByTestId("alarm-summary")).toHaveText("2 to acknowledge, 1 acknowledged");
  });

  test("acknowledging asks the server and the list then shows the new state", async ({ page }) => {
    await signedIn(page);
    let acknowledged = false;
    const state = await mockApi(page, {
      overview: () =>
        overviewOf(session("B1", { open_alarms: [alarm({ state: acknowledged ? "ACKNOWLEDGED" : "ACTIVE" })] })),
      acknowledge: () => {
        acknowledged = true;
        return { status: 200, body: alarm({ state: "ACKNOWLEDGED" }) };
      },
    });
    await page.goto("/");
    await page.getByTestId("acknowledge").click();
    // within 1 s: sooner than the next poll (2 s), so this is the page's own refresh after the click
    await expect(page.getByTestId("alarm-state")).toHaveText("acknowledged", { timeout: 1_000 });
    await expect(page.getByTestId("acknowledge")).toHaveCount(0);
    expect(state.calls.acknowledge).toEqual(["al-1"]);
  });

  test("a 409 (someone was first) is explained and the list is refreshed, not left stale", async ({ page }) => {
    await signedIn(page);
    let taken = false;
    const state = await mockApi(page, {
      overview: () =>
        overviewOf(session("B1", { open_alarms: [alarm({ state: taken ? "ACKNOWLEDGED" : "ACTIVE" })] })),
      acknowledge: () => {
        taken = true; // the colleague's click arrived just before ours
        return { status: 409, body: { type: "/problems/alarm-not-active", title: "Alarm is acknowledged", status: 409, code: "ALARM_NOT_ACTIVE" } };
      },
    });
    await page.goto("/");
    await page.getByTestId("acknowledge").click();
    await expect(page.getByTestId("alarm-message")).toContainText("A colleague has already acknowledged"); // O-2
    await expect(page.getByTestId("alarm-state")).toHaveText("acknowledged", { timeout: 1_000 }); // refreshed at once
    expect(state.calls.acknowledge).toHaveLength(1);
  });

  test("a physician can acknowledge too; the page offers no button to a role that cannot", async ({ page }) => {
    await signedIn(page);
    await mockApi(page, {
      role: "PHYSICIAN",
      overview: () => overviewOf(session("B1", { open_alarms: [alarm()] })),
    });
    await page.goto("/");
    await expect(page.getByTestId("acknowledge")).toBeVisible();
  });
});

test.describe("devices (REQ-CON-05)", () => {
  test("a lost connection is written out, with how long, next to the device", async ({ page }) => {
    await signedIn(page);
    const lost = session("B1", {
      devices: [
        {
          device_id: "d1",
          serial: "SN-PO-0001",
          kind: "PULSE_OXIMETER",
          connection: "LOST",
          connection_since: new Date(Date.now() - 4 * 60_000).toISOString(),
        },
      ],
    });
    await mockApi(page, { overview: () => overviewOf(lost) });
    await page.goto("/");
    const device = page.getByTestId("device-SN-PO-0001");
    await expect(device).toHaveAttribute("data-connection", "LOST");
    await expect(device.getByTestId("connection")).toContainText("Connection LOST for 4 min");
  });
});

test.describe("trends (REQ-VIEW-03)", () => {
  test("choosing a patient asks for the history of all three parameters", async ({ page }) => {
    await signedIn(page);
    const state = await mockApi(page);
    await page.goto("/");
    await page.getByTestId("name").click();
    await expect(page.getByTestId("trends")).toBeVisible();
    for (const parameter of ["PR", "SPO2", "RR"]) {
      await expect(page.getByTestId(`trend-${parameter}`)).toHaveAttribute("data-state", "ready");
    }
    expect(state.calls.history).toBeGreaterThanOrEqual(3);
    await expect(page.getByText("No readings in this period.").first()).toBeVisible();
  });

  test("an alarm of the patient is drawn on the same time line (REQ-VIEW-03)", async ({ page }) => {
    await signedIn(page);
    const started = new Date(Date.now() - 2 * 60_000).toISOString();
    await mockApi(page, {
      overview: () => overviewOf(session("B1", { open_alarms: [alarm({ started_at: started })] })),
    });
    await page.goto("/");
    await page.getByTestId("name").click();
    await expect(page.getByTestId("trend-PR").getByTestId("trend-alarm")).toHaveCount(1);
    await expect(page.getByTestId("trend-SPO2").getByTestId("trend-alarm")).toHaveCount(0); // a PR alarm
  });
});
