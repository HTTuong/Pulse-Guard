// The page against the real backend, its database and the sensor simulator (tests.system.ui_world).
// Slow on purpose: it is the one place where the page, the API and real timing meet. What a real
// backend cannot do on cue is in tests/mocked. One world for the whole file, tests in order; each test
// uses its own bed so that they do not disturb each other, and the one that stops the backend is last.

import { expect, test, type Page } from "@playwright/test";

import { startWorld, type World } from "../support/world";

test.describe.configure({ mode: "serial" });

let world: World;

test.beforeAll(async () => {
  world = await startWorld();
  // Bed 1 drifts into tachycardia (an alarm about a minute in); bed 2 stays normal for the whole file.
  await world.command({ op: "admit", number: 1, given_name: "Anna" });
  await world.command({ op: "monitor", bed: 1 });
  await world.command({ op: "sensor", bed: 1, serial: "SN-PO-0001", scenario: "tachycardia", seconds: 400 });
  await world.command({ op: "admit", number: 2, given_name: "Ben" });
  await world.command({ op: "monitor", bed: 2 });
  await world.command({ op: "sensor", bed: 2, serial: "SN-PO-0002", scenario: "normal", seconds: 600 });
  await world.command({ op: "admit_other", given_name: "Olga", family_name: "Other" });
});

test.afterAll(async () => {
  await world?.stop();
});

async function signIn(page: Page, who: string): Promise<void> {
  const user = world.users[who];
  if (!user) throw new Error(`no user ${who}`);
  await page.goto(world.url);
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password").fill(user.password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

const card = (page: Page, bed: string) => page.locator(`[data-testid=patient-card][data-bed=${bed}]`);

test("live update: readings from the simulator appear, and a sensor that stops turns the value not current", async ({ page }) => {
  await world.command({ op: "admit", number: 3, given_name: "Cleo" });
  await world.command({ op: "monitor", bed: 3 });
  await world.command({ op: "sensor", bed: 3, serial: "SN-PO-0003", scenario: "normal", seconds: 10 });
  await signIn(page, "nurse");

  const pr = card(page, "B3").getByTestId("vital-PR");
  await expect(pr).toHaveAttribute("data-state", "current", { timeout: 20_000 });
  await expect(pr.getByTestId("value")).toHaveText(/^\d+$/);
  await expect(page.getByTestId("updated")).toHaveText(/Updated (just now|[0-3] s ago)/);

  // The simulator stops after 10 s: 15 s later the server calls the value stale, and the page shows it.
  await expect(pr).toHaveAttribute("data-state", "not-current", { timeout: 40_000 });
  await expect(pr.getByTestId("value")).toHaveText(/^\d+$/); // still there, not hidden
  // and the device is reported lost, in words
  await expect(card(page, "B3").getByTestId("device-SN-PO-0003")).toHaveAttribute("data-connection", "LOST", {
    timeout: 30_000,
  });
  await expect(page.locator("[data-testid=alarm-row][data-code=SENSOR_LOST]")).toHaveCount(1, { timeout: 30_000 });
});

test("acknowledge: the tachycardia alarm is raised, acknowledged in the page, and the server agrees", async ({ page }) => {
  await signIn(page, "nurse");
  const row = page.locator("[data-testid=alarm-row][data-code=PR_HIGH][data-bed=B1]");
  await expect(row).toHaveAttribute("data-state", "ACTIVE", { timeout: 120_000 });
  await expect(card(page, "B1").getByTestId("alarm-count")).toBeVisible();

  await row.getByTestId("acknowledge").click();
  await expect(row).toHaveAttribute("data-state", "ACKNOWLEDGED");
  await expect(row.getByTestId("acknowledge")).toHaveCount(0);

  const alarms = (await world.command({ op: "alarms", bed: 1 })) as { code: string; state: string }[];
  expect(alarms.find((a) => a.code === "PR_HIGH")?.state).toBe("ACKNOWLEDGED");
});

test("trends: the chart of the patient with the alarm shows readings and the alarm on the same line", async ({ page }) => {
  await signIn(page, "physician");
  await card(page, "B1").getByTestId("name").click();
  const chart = page.getByTestId("trend-PR");
  await expect(chart).toHaveAttribute("data-state", "ready");
  await expect(chart.getByTestId("trend-line").first()).toBeVisible();
  await expect(chart.getByTestId("trend-alarm")).toHaveCount(1);
});

test.describe("the view by role (REQ-ACC-02)", () => {
  test("a nurse and a physician of the unit see the patients of the unit", async ({ page }) => {
    for (const who of ["nurse", "physician"]) {
      await page.context().clearCookies();
      await page.goto(world.url);
      await page.evaluate(() => sessionStorage.clear());
      await signIn(page, who);
      await expect(page.getByTestId("role")).toHaveText(who);
      await expect(page.getByTestId("units")).toHaveText("W1");
      await expect(card(page, "B1")).toBeVisible();
      await expect(card(page, "B2")).toBeVisible();
      await expect(page.getByTestId("unit-W2")).toHaveCount(0);
    }
  });

  test("a nurse of another unit sees only that unit's patient", async ({ page }) => {
    await signIn(page, "nurse2");
    await expect(page.getByTestId("units")).toHaveText("W2");
    await expect(page.getByTestId("patient-card")).toHaveCount(1);
    await expect(page.getByTestId("name")).toHaveText("Other, Olga");
    await expect(page.getByTestId("unit-W1")).toHaveCount(0); // bed labels repeat between units: look at the unit
    await expect(page.getByText("Anna")).toHaveCount(0);
  });

  for (const who of ["technician", "admin"]) {
    test(`a ${who} gets the no-access page and no patient data`, async ({ page }) => {
      await signIn(page, who);
      await expect(page.getByTestId("no-access")).toBeVisible();
      await expect(page.getByTestId("patient-card")).toHaveCount(0);
      await expect(page.getByTestId("alarm-panel")).toHaveCount(0);
    });
  }

  test("a wrong password is refused with the same words as a wrong email", async ({ page }) => {
    await page.goto(world.url);
    await page.getByLabel("Email").fill("nurse@example.com");
    await page.getByLabel("Password").fill("not-the-password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert")).toHaveText("The email or the password is not right.");
  });
});

test("the backend stops: after 10 s every value is marked, and the page recovers when it is back", async ({ page }) => {
  await signIn(page, "nurse");
  await expect(card(page, "B2").getByTestId("vital-PR")).toHaveAttribute("data-state", "current", { timeout: 20_000 });

  await world.command({ op: "backend", action: "stop" });
  await expect(page.getByTestId("banner")).toContainText("No answer from the server", { timeout: 20_000 });
  await expect(card(page, "B2").getByTestId("vital-PR")).toHaveAttribute("data-state", "not-current");

  await world.command({ op: "backend", action: "start" });
  await expect(page.getByTestId("banner")).toHaveCount(0, { timeout: 30_000 });
});
