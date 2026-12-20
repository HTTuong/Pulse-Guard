// Found by hand in the exploratory session of lesson 35/01 (docs/exploratory-testing.md): the page
// scrolled sideways on a narrow window, and a long patient name ran out of its card. The names and
// the window sizes are the ones that session used.

import { expect, test, type Page } from "@playwright/test";

import { alarm, mockApi, overviewOf, session, signedIn } from "../support/mock";

// The API allows a given name of 100 characters; an unbroken one cannot wrap at a space.
const LONG_NAME = "Z".repeat(100);

const crowded = () =>
  overviewOf(
    session("B1", {
      patient: { id: "p-1", mrn: "TEST-0001", given_name: LONG_NAME, family_name: "Aalto", birth_year: 1950 },
      open_alarms: [alarm({ id: "al-1", priority: "HIGH" }), alarm({ id: "al-2", priority: "MEDIUM", state: "ACKNOWLEDGED" })],
    }),
    session("B2"),
  );

/** How many pixels the page is wider than the window: 0 or less means no sideways scrolling. */
const sideways = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test.describe("layout (found by hand in lesson 35/01)", () => {
  for (const [name, width] of [["a phone", 375], ["a page zoomed to 200 % on a laptop", 640], ["a ward screen", 1280]] as const) {
    test(`on ${name} (${width} px) the page does not scroll sideways, with a 100 character name and alarms`, async ({ page }) => {
      await signedIn(page);
      await mockApi(page, { overview: crowded });
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/");
      await expect(page.getByTestId("alarm-row")).toHaveCount(2);
      expect(await sideways(page)).toBeLessThanOrEqual(0);
    });
  }

  test("the name of a patient stays inside its card", async ({ page }) => {
    await signedIn(page);
    await mockApi(page, { overview: crowded });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/");
    const card = (await page.getByTestId("patient-card").first().boundingBox())!;
    const name = (await page.getByTestId("patient-card").first().getByTestId("name").boundingBox())!;
    expect(name.x + name.width).toBeLessThanOrEqual(card.x + card.width);
  });
});
