// Alarm panel and device status, decided without React (tested in alarms.test.ts).

import type { Alarm, Role, SessionDevice } from "./api";
import type { OverviewSession } from "./api";

const CODE_TEXT: Record<string, string> = {
  PR_HIGH: "Pulse rate too high",
  PR_LOW: "Pulse rate too low",
  SPO2_LOW: "SpO2 too low",
  RR_HIGH: "Respiration rate too high",
  RR_LOW: "Respiration rate too low",
  SENSOR_LOST: "Sensor lost",
  MONITOR_LOST: "Monitor lost",
};

export const alarmText = (alarm: Pick<Alarm, "code">): string => CODE_TEXT[alarm.code] ?? alarm.code;

export interface PanelRow {
  alarm: Alarm;
  sessionId: string;
  bed: string;
  patient: string;
  text: string;
  /** an active alarm shouts; an acknowledged one stays listed until its condition ends */
  needsAction: boolean;
}

const PRIORITY_RANK: Record<string, number> = { HIGH: 0, MEDIUM: 1 };
const STATE_RANK: Record<string, number> = { ACTIVE: 0, ACKNOWLEDGED: 1, RESOLVED: 2 };

/**
 * Every open alarm of the signed-in user's patients, the one that needs a person first:
 * active before acknowledged, HIGH before MEDIUM, and the oldest first among equals.
 */
export function panelRows(sessions: OverviewSession[]): PanelRow[] {
  const rows: PanelRow[] = [];
  for (const session of sessions) {
    for (const alarm of session.open_alarms) {
      const { given_name, family_name } = session.patient;
      rows.push({
        alarm,
        sessionId: session.session_id,
        bed: session.bed_label,
        patient: `${family_name}, ${given_name}`,
        text: alarmText(alarm),
        needsAction: alarm.state === "ACTIVE",
      });
    }
  }
  return rows.sort(
    (a, b) =>
      (STATE_RANK[a.alarm.state] ?? 9) - (STATE_RANK[b.alarm.state] ?? 9) ||
      (PRIORITY_RANK[a.alarm.priority] ?? 9) - (PRIORITY_RANK[b.alarm.priority] ?? 9) ||
      a.alarm.started_at.localeCompare(b.alarm.started_at) ||
      a.alarm.id.localeCompare(b.alarm.id),
  );
}

/** Only an active alarm can be acknowledged, and only by a nurse or a physician (the server decides again). */
export const canAcknowledge = (role: Role, alarm: Pick<Alarm, "state">): boolean =>
  (role === "NURSE" || role === "PHYSICIAN") && alarm.state === "ACTIVE";

export type AckOutcome =
  | { kind: "done" }
  | { kind: "already"; text: string }
  | { kind: "failed"; text: string };

/** What to tell the person after the acknowledge call; 409 means someone else was first or the alarm ended. */
export function ackOutcome(error: unknown): AckOutcome {
  if (error === null) return { kind: "done" };
  const status = typeof error === "object" && error !== null && "status" in error ? (error as { status: number }).status : 0;
  if (status === 409) {
    return { kind: "already", text: "This alarm is no longer active; the list has been refreshed." };
  }
  if (status === 403) return { kind: "failed", text: "You are not allowed to acknowledge alarms for this unit." };
  return { kind: "failed", text: "The alarm could not be acknowledged. Try again." };
}

export interface DeviceView {
  deviceId: string;
  serial: string;
  kindText: string;
  connection: SessionDevice["connection"];
  /** the words next to the serial; LOST is spelled out with how long, never only a colour */
  text: string;
  /** true for LOST: drawn as a warning */
  alert: boolean;
}

const KIND_TEXT: Record<string, string> = {
  PATIENT_MONITOR: "Patient monitor",
  PULSE_OXIMETER: "Pulse oximeter",
  RESPIRATION: "Respiration sensor",
};

export function deviceViews(devices: SessionDevice[], now: number): DeviceView[] {
  return devices.map((d) => {
    const since = d.connection_since ? Date.parse(d.connection_since) : null;
    const minutes = since === null ? null : Math.max(0, Math.floor((now - since) / 60000));
    const lasting = minutes === null ? "" : minutes < 1 ? " for under a minute" : ` for ${minutes} min`;
    const text =
      d.connection === "LOST"
        ? `Connection LOST${lasting}`
        : d.connection === "UNKNOWN"
          ? "Connection not known yet"
          : "Connected";
    return {
      deviceId: d.device_id,
      serial: d.serial,
      kindText: KIND_TEXT[d.kind] ?? d.kind,
      connection: d.connection,
      text,
      alert: d.connection === "LOST",
    };
  });
}
