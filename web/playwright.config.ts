import { existsSync } from "node:fs";

import { defineConfig } from "@playwright/test";

// Two projects, as docs/ui-testing.md explains:
//   mocked: the page against a scripted backend (page.route); fast, deterministic, can do what a real
//           backend will not (a server that stops answering for exactly 10 s, a 409 race).
//   real:   the page against the real backend and database, with the simulator sending readings;
//           slow, and the only place where the API types and the page are checked against each other.
// Chrome is the one on the machine when there is one (PULSEGUARD_CHROME, or the usual Linux path);
// otherwise Playwright's own download is used.
const chrome = process.env.PULSEGUARD_CHROME ?? (existsSync("/usr/bin/google-chrome") ? "/usr/bin/google-chrome" : undefined);
const MOCKED_PORT = 4173;

export default defineConfig({
  testDir: "tests",
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: [["list"], ["junit", { outputFile: "test-results/junit.xml" }]],
  timeout: 30_000,
  expect: { timeout: 8_000 },
  use: {
    launchOptions: {
      ...(chrome ? { executablePath: chrome } : {}),
      args: ["--no-sandbox", "--no-proxy-server"],
    },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "mocked", testDir: "tests/mocked", use: { baseURL: `http://127.0.0.1:${MOCKED_PORT}` } },
    { name: "real", testDir: "tests/real", timeout: 180_000 },
  ],
  // The built page, served with /api pointing nowhere: the mocked project must answer every call itself
  // (an unmocked call becomes a 502 and fails the test loudly). The real project starts its own server.
  webServer: {
    command: "node node_modules/vite/bin/vite.js build && node node_modules/vite/bin/vite.js preview",
    url: `http://127.0.0.1:${MOCKED_PORT}`,
    env: { PULSEGUARD_API: "http://127.0.0.1:9", PULSEGUARD_WEB_PORT: String(MOCKED_PORT) },
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
