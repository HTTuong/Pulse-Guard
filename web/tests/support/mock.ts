// A scripted backend for the "mocked" project: page.route answers every /api call from a state the test
// holds and can change while the page is open. Shapes follow docs/openapi.yaml (the contract test in
// tests/test_web_contract.py keeps src/api.ts in line with it; here the shapes are the test's own).

import type { Page, Route } from "@playwright/test";

type Json = Record<string, unknown>;

export interface MockState {
  role: "NURSE" | "PHYSICIAN" | "TECHNICIAN" | "ADMIN";
  /** what GET /overview does: a body, an HTTP status, "hang" (never answers) or "drop" (connection error) */
  overview: () => Json | { status: number } | "hang" | "drop";
  /** what POST /alarms/{id}/acknowledge does */
  acknowledge: (alarmId: string) => { status: number; body?: Json };
  calls: { overview: number; acknowledge: string[]; history: number };
}

export const UNIT = { id: "u-w1", code: "W1", name: "Ward 1" };

export function alarm(over: Json = {}): Json {
  return {
    id: "al-1",
    session_id: "s-1",
    kind: "PHYSIOLOGICAL",
    code: "PR_HIGH",
    parameter: "PR",
    device_id: null,
    priority: "MEDIUM",
    state: "ACTIVE",
    condition_cleared: false,
    escalated: false,
    started_at: "2026-12-18T10:00:00Z",
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolution: null,
    ...over,
  };
}

export function session(bed: string, over: Json = {}): Json {
  return {
    session_id: `s-${bed}`,
    patient: { id: `p-${bed}`, mrn: "TEST-0001", given_name: "Anna", family_name: "Aalto", birth_year: 1950 },
    unit_id: UNIT.id,
    bed_label: bed,
    vitals: [
      { parameter: "PR", value: 72, measured_at: "2026-12-18T10:00:00Z", stale: false, alarm_ids: [] },
      { parameter: "SPO2", value: 97, measured_at: "2026-12-18T10:00:00Z", stale: false, alarm_ids: [] },
      { parameter: "RR", value: null, measured_at: null, stale: false, alarm_ids: [] },
    ],
    open_alarms: [],
    devices: [
      {
        device_id: `d-${bed}`,
        serial: `SN-PO-${bed}`,
        kind: "PULSE_OXIMETER",
        connection: "CONNECTED",
        connection_since: "2026-12-18T09:00:00Z",
      },
    ],
    ...over,
  };
}

export const overviewOf = (...sessions: Json[]): Json => ({ server_time: "2026-12-18T10:00:05Z", sessions });

export async function mockApi(page: Page, overrides: Partial<MockState> = {}): Promise<MockState> {
  const state: MockState = {
    role: "NURSE",
    overview: () => overviewOf(session("B1")),
    acknowledge: () => ({ status: 200, body: alarm({ state: "ACKNOWLEDGED" }) }),
    calls: { overview: 0, acknowledge: [], history: 0 },
    ...overrides,
  };
  const json = (route: Route, status: number, body: unknown) =>
    route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/login") return json(route, 200, { access_token: "t", role: state.role, expires_at: "2099-01-01T00:00:00Z" });
    if (path === "/auth/me") return json(route, 200, { user_id: "u-1", role: state.role, unit_ids: [UNIT.id] });
    if (path === "/units") return json(route, 200, [UNIT]);
    if (path === "/overview") {
      state.calls.overview += 1;
      const answer = state.overview();
      if (answer === "hang") return; // the request stays open until the page gives up
      if (answer === "drop") return route.abort("connectionrefused");
      if ("status" in answer) return json(route, answer.status as number, { code: "X", title: "Problem" });
      return json(route, 200, answer);
    }
    const ack = path.match(/^\/alarms\/([^/]+)\/acknowledge$/);
    if (ack?.[1]) {
      state.calls.acknowledge.push(ack[1]);
      const result = state.acknowledge(ack[1]);
      return json(route, result.status, result.body ?? { code: "ALARM_NOT_ACTIVE", title: "Conflict" });
    }
    if (/^\/sessions\/[^/]+\/measurements$/.test(path)) {
      state.calls.history += 1;
      return json(route, 200, {
        parameter: url.searchParams.get("parameter"),
        start: url.searchParams.get("from"),
        end: url.searchParams.get("to"),
        downsampled: false,
        total: 0,
        items: [],
        next_cursor: null,
      });
    }
    return json(route, 502, { code: "UNMOCKED", title: `the test did not mock ${path}` });
  });
  return state;
}

/** Skip the sign-in page: the page keeps its token in sessionStorage. */
export async function signedIn(page: Page): Promise<void> {
  await page.addInitScript(() => sessionStorage.setItem("pulseguard.token", "test-token"));
}
