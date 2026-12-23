import { describe, expect, it } from "vitest";

import { ackOutcome, alarmText, canAcknowledge, deviceViews, panelRows } from "./alarms";
import { ApiError } from "./api";
import type { Alarm, OverviewSession, SessionDevice } from "./api";

const alarm = (over: Partial<Alarm>): Alarm => ({
  id: "a1",
  session_id: "s1",
  kind: "PHYSIOLOGICAL",
  code: "PR_HIGH",
  priority: "MEDIUM",
  state: "ACTIVE",
  condition_cleared: false,
  escalated: false,
  started_at: "2026-12-18T10:00:00Z",
  ...over,
});

const session = (bed: string, alarms: Alarm[]): OverviewSession => ({
  session_id: `s-${bed}`,
  patient: { id: "p", mrn: "TEST-0001", given_name: "Anna", family_name: "Aalto", birth_year: null },
  unit_id: "u",
  bed_label: bed,
  vitals: [],
  open_alarms: alarms,
  devices: [],
});

describe("alarm panel order", () => {
  it("puts what needs a person first, then priority, then oldest first (REQ-VIEW-02, O-4)", () => {
    const rows = panelRows([
      session("B1", [
        alarm({ id: "ack-high", state: "ACKNOWLEDGED", priority: "HIGH", started_at: "2026-12-18T09:00:00Z" }),
        alarm({ id: "act-med-new", started_at: "2026-12-18T10:05:00Z" }),
        alarm({ id: "act-med-old", started_at: "2026-12-18T10:01:00Z" }),
      ]),
      session("B2", [alarm({ id: "act-high", priority: "HIGH", started_at: "2026-12-18T10:09:00Z" })]),
    ]);
    expect(rows.map((r) => r.alarm.id)).toEqual(["act-high", "act-med-old", "act-med-new", "ack-high"]);
  });
  it("says whose alarm it is and whether it needs a person", () => {
    const [row] = panelRows([session("B1", [alarm({})])]);
    expect(row).toMatchObject({ bed: "B1", patient: "Aalto, Anna", text: "Pulse rate too high", needsAction: true });
  });
  it("is empty without alarms", () => {
    expect(panelRows([session("B1", [])])).toEqual([]);
  });
  it("has words for every alarm code of the API", () => {
    for (const code of ["PR_HIGH", "PR_LOW", "SPO2_LOW", "RR_HIGH", "RR_LOW", "SENSOR_LOST", "MONITOR_LOST"]) {
      expect(alarmText({ code: code as Alarm["code"] })).not.toBe(code);
    }
  });
});

describe("who can acknowledge", () => {
  it("nurse and physician, active alarms only", () => {
    expect(canAcknowledge("NURSE", { state: "ACTIVE" })).toBe(true);
    expect(canAcknowledge("PHYSICIAN", { state: "ACTIVE" })).toBe(true);
    expect(canAcknowledge("NURSE", { state: "ACKNOWLEDGED" })).toBe(false);
    expect(canAcknowledge("TECHNICIAN", { state: "ACTIVE" })).toBe(false);
    expect(canAcknowledge("ADMIN", { state: "ACTIVE" })).toBe(false);
  });
  it("explains a 409 as 'no longer active' and refreshes, not as a failure to retry", () => {
    expect(ackOutcome(null).kind).toBe("done");
    expect(ackOutcome(new ApiError(409, "ALARM_NOT_ACTIVE", "Conflict"))).toMatchObject({ kind: "already" });
  });
  it("says who was first when the server says it (O-2): a colleague, or the alarm ended", () => {
    const acknowledged = ackOutcome(new ApiError(409, "ALARM_NOT_ACTIVE", "Alarm is acknowledged"));
    expect(acknowledged).toMatchObject({ kind: "already" });
    expect(acknowledged.kind === "already" && acknowledged.text).toContain("colleague");
    const resolved = ackOutcome(new ApiError(409, "ALARM_NOT_ACTIVE", "Alarm is resolved"));
    expect(resolved.kind === "already" && resolved.text).toContain("ended");
    expect(ackOutcome(new ApiError(403, "FORBIDDEN", "Forbidden")).kind).toBe("failed");
    expect(ackOutcome(new Error("x")).kind).toBe("failed");
  });
});

describe("device status", () => {
  const NOW = Date.parse("2026-12-18T10:10:00Z");
  const device = (over: Partial<SessionDevice>): SessionDevice => ({
    device_id: "d1",
    serial: "SN-PO-0001",
    kind: "PULSE_OXIMETER",
    connection: "CONNECTED",
    connection_since: "2026-12-18T10:00:00Z",
    ...over,
  });
  it("shows a lost connection in words, with how long", () => {
    const [view] = deviceViews([device({ connection: "LOST", connection_since: "2026-12-18T10:07:00Z" })], NOW);
    expect(view).toMatchObject({ alert: true, text: "Connection LOST for 3 min", kindText: "Pulse oximeter" });
  });
  it("does not alarm for connected or not yet known", () => {
    const views = deviceViews([device({}), device({ device_id: "d2", connection: "UNKNOWN", connection_since: null })], NOW);
    expect(views.map((v) => [v.alert, v.text])).toEqual([
      [false, "Connected"],
      [false, "Connection not known yet"],
    ]);
  });
  it("says 'under a minute' for a fresh loss", () => {
    const [view] = deviceViews([device({ connection: "LOST", connection_since: "2026-12-18T10:09:40Z" })], NOW);
    expect(view?.text).toBe("Connection LOST for under a minute");
  });
});
