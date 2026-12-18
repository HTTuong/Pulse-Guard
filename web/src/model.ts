// What the central view shows, decided without React: a function of the server's answer and of
// how long ago the last answer came. Everything here is tested in model.test.ts.

import type { OverviewSession, Parameter, Unit, Vital } from "./api";
import { valuesAreCurrent } from "./poller";

export const UNIT_OF: Record<Parameter, string> = { PR: "bpm", SPO2: "%", RR: "/min" };
export const LABEL_OF: Record<Parameter, string> = { PR: "Pulse rate", SPO2: "SpO2", RR: "Resp. rate" };

export type VitalState = "current" | "not-current" | "never";

export interface VitalView {
  parameter: Parameter;
  label: string;
  unit: string;
  /** "--" when nothing has been measured */
  text: string;
  state: VitalState;
  /** why a value is not current, in words, for the person looking at it */
  why: string | null;
  alarmIds: string[];
}

/**
 * One vital sign as it is drawn. A value is "not current" when the server says it is stale
 * (15 s, REQ-VIEW-01) or when this view has not heard from the server for 10 s (REQ-VIEW-04): the
 * old value stays visible, marked, and never looks like a live one.
 */
export function viewOfVital(vital: Vital, answersAreCurrent: boolean): VitalView {
  const base = {
    parameter: vital.parameter,
    label: LABEL_OF[vital.parameter],
    unit: UNIT_OF[vital.parameter],
    alarmIds: vital.alarm_ids,
  };
  if (vital.value === null) {
    return { ...base, text: "--", state: "never", why: "Not measured yet" };
  }
  const text = Number.isInteger(vital.value) ? String(vital.value) : vital.value.toFixed(1);
  if (!answersAreCurrent) {
    return { ...base, text, state: "not-current", why: "No answer from the server" };
  }
  if (vital.stale) {
    return { ...base, text, state: "not-current", why: "Older than 15 s" };
  }
  return { ...base, text, state: "current", why: null };
}

export function patientName(session: OverviewSession): string {
  const { given_name, family_name } = session.patient;
  return `${family_name}, ${given_name}`;
}

export interface Group {
  unitId: string;
  unitCode: string;
  unitName: string;
  sessions: OverviewSession[];
}

/** The server's order is kept (unit code, then bed in reading order); only the headings are added. */
export function groupByUnit(sessions: OverviewSession[], units: Unit[]): Group[] {
  const groups: Group[] = [];
  for (const session of sessions) {
    let group = groups.find((g) => g.unitId === session.unit_id);
    if (!group) {
      const unit = units.find((u) => u.id === session.unit_id);
      group = {
        unitId: session.unit_id,
        unitCode: unit?.code ?? "?",
        unitName: unit?.name ?? "",
        sessions: [],
      };
      groups.push(group);
    }
    group.sessions.push(session);
  }
  return groups;
}

export interface Banner {
  kind: "none" | "no-answer";
  text: string;
}

/** The line across the top: it appears when the last good answer is 10 s old or more. */
export function bannerFor(lastAnswerAt: number | null, now: number): Banner {
  if (valuesAreCurrent(lastAnswerAt, now)) return { kind: "none", text: "" };
  if (lastAnswerAt === null) {
    return { kind: "no-answer", text: "Waiting for the first answer from the server" };
  }
  const seconds = Math.floor((now - lastAnswerAt) / 1000);
  return {
    kind: "no-answer",
    text: `No answer from the server for ${seconds} s. The values below are not current.`,
  };
}

/** "3 s ago" for the note that says when the view was last updated. */
export function ago(lastAnswerAt: number | null, now: number): string {
  if (lastAnswerAt === null) return "never";
  const seconds = Math.max(0, Math.floor((now - lastAnswerAt) / 1000));
  return seconds < 1 ? "just now" : `${seconds} s ago`;
}
