import { describe, expect, it, vi } from "vitest";

import type { OverviewSession, Vital } from "./api";
import { ago, bannerFor, groupByUnit, patientName, viewOfVital } from "./model";
import { createPoller, NO_ANSWER_MS, POLL_MS, REQUEST_TIMEOUT_MS, valuesAreCurrent } from "./poller";
import type { Clock } from "./poller";

const vital = (over: Partial<Vital> = {}): Vital => ({
  parameter: "PR",
  value: 72,
  measured_at: "2026-12-18T10:00:00Z",
  stale: false,
  alarm_ids: [],
  ...over,
});

describe("one vital sign", () => {
  it("is current when the server says so and answers are coming", () => {
    expect(viewOfVital(vital(), true)).toMatchObject({ text: "72", state: "current", why: null, unit: "bpm" });
  });
  it("keeps the old value but marks it when the server calls it stale (15 s)", () => {
    expect(viewOfVital(vital({ stale: true }), true)).toMatchObject({
      text: "72",
      state: "not-current",
      why: "Older than 15 s",
    });
  });
  it("marks every value when there has been no answer for 10 s, whatever the server said before", () => {
    expect(viewOfVital(vital({ stale: false }), false)).toMatchObject({
      state: "not-current",
      why: "No answer from the server",
    });
  });
  it("shows a dash, never a zero, for a value that was never measured", () => {
    expect(viewOfVital(vital({ value: null, measured_at: null, stale: true }), true)).toMatchObject({
      text: "--",
      state: "never",
    });
    expect(viewOfVital(vital({ value: null, measured_at: null }), false).state).toBe("never");
  });
  it("shows a zero as a zero and one decimal when there is one", () => {
    expect(viewOfVital(vital({ value: 0 }), true).text).toBe("0");
    expect(viewOfVital(vital({ parameter: "SPO2", value: 97.5 }), true)).toMatchObject({ text: "97.5", unit: "%" });
  });
  it("carries the alarms that belong to it", () => {
    expect(viewOfVital(vital({ alarm_ids: ["a1"] }), true).alarmIds).toEqual(["a1"]);
  });
});

describe("the 10 s rule (REQ-VIEW-04)", () => {
  it("is current just under 10 s and not current at exactly 10 s", () => {
    expect(valuesAreCurrent(1000, 1000 + NO_ANSWER_MS - 1)).toBe(true);
    expect(valuesAreCurrent(1000, 1000 + NO_ANSWER_MS)).toBe(false);
  });
  it("is not current before any answer", () => {
    expect(valuesAreCurrent(null, 0)).toBe(false);
  });
  it("shows a banner with the seconds from 10 s on, and none before", () => {
    expect(bannerFor(0, 9999).kind).toBe("none");
    expect(bannerFor(0, 10000).text).toBe("No answer from the server for 10 s. The values below are not current.");
    expect(bannerFor(0, 47500).text).toContain("47 s");
    expect(bannerFor(null, 5).text).toContain("first answer");
  });
  it("says how long ago the last answer was", () => {
    expect(ago(null, 5)).toBe("never");
    expect(ago(1000, 1400)).toBe("just now");
    expect(ago(1000, 4200)).toBe("3 s ago");
    expect(ago(5000, 1000)).toBe("just now");
  });
});

const session = (unit: string, bed: string, family = "Virtanen"): OverviewSession => ({
  session_id: `${unit}-${bed}`,
  patient: { id: "p", mrn: "m", given_name: "Anna", family_name: family, birth_year: null },
  unit_id: unit,
  bed_label: bed,
  vitals: [],
  open_alarms: [],
  devices: [],
});

describe("the list", () => {
  it("keeps the server's order and only adds a heading for each unit", () => {
    const groups = groupByUnit(
      [session("u1", "A1"), session("u1", "A2"), session("u2", "B1")],
      [
        { id: "u2", code: "W2", name: "Ward 2" },
        { id: "u1", code: "W1", name: "Ward 1" },
      ],
    );
    expect(groups.map((g) => [g.unitCode, g.sessions.map((s) => s.bed_label)])).toEqual([
      ["W1", ["A1", "A2"]],
      ["W2", ["B1"]],
    ]);
  });
  it("does not lose a patient whose unit is not in the list", () => {
    const groups = groupByUnit([session("u9", "C1")], []);
    expect(groups).toHaveLength(1);
    expect(groups[0]).toMatchObject({ unitCode: "?", sessions: [{ bed_label: "C1" }] });
  });
  it("writes the name family name first", () => {
    expect(patientName(session("u", "b", "Korhonen"))).toBe("Korhonen, Anna");
  });
});

// ---- the poller, with a clock that the test moves ----------------------------------------------

class FakeClock implements Clock {
  time = 0;
  private timers: { at: number; run: () => void; id: number; live: boolean }[] = [];
  private next = 1;
  now(): number {
    return this.time;
  }
  setTimeout(run: () => void, ms: number): unknown {
    const timer = { at: this.time + ms, run, id: this.next++, live: true };
    this.timers.push(timer);
    return timer.id;
  }
  clearTimeout(handle: unknown): void {
    for (const t of this.timers) if (t.id === handle) t.live = false;
  }
  async advance(ms: number): Promise<void> {
    const end = this.time + ms;
    for (;;) {
      const due = this.timers.filter((t) => t.live && t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      this.time = due.at;
      due.live = false;
      due.run();
      await Promise.resolve();
      await Promise.resolve();
    }
    this.time = end;
  }
}

function pollerWith(fetchers: ((signal: AbortSignal) => Promise<string>)[]) {
  const clock = new FakeClock();
  const answers: [string, number][] = [];
  const failures: [unknown, number][] = [];
  let call = 0;
  let verdict: "stop" | "go on" = "go on";
  const fetch = vi.fn((signal: AbortSignal) => fetchers[Math.min(call++, fetchers.length - 1)]!(signal));
  const poller = createPoller<string>({
    fetch,
    clock,
    onAnswer: (value, at) => answers.push([value, at]),
    onFailure: (error, at) => {
      failures.push([error, at]);
      return verdict;
    },
  });
  return { clock, poller, answers, failures, fetch, stopOn: () => (verdict = "stop") };
}

const ok = (value: string) => () => Promise.resolve(value);
const never = (signal: AbortSignal) =>
  new Promise<string>((_, reject) => signal.addEventListener("abort", () => reject(new Error("aborted"))));

describe("the poller", () => {
  it("asks at once, then again 2 s after each answer", async () => {
    const t = pollerWith([ok("a"), ok("b"), ok("c")]);
    t.poller.start();
    await t.clock.advance(0);
    expect(t.answers).toEqual([["a", 0]]);
    await t.clock.advance(POLL_MS - 1);
    expect(t.fetch).toHaveBeenCalledTimes(1);
    await t.clock.advance(1);
    expect(t.answers.map((a) => a[0])).toEqual(["a", "b"]);
    await t.clock.advance(POLL_MS);
    expect(t.answers.map((a) => a[0])).toEqual(["a", "b", "c"]);
  });

  it("never has two requests out: the next poll waits for the slow one", async () => {
    let release: (v: string) => void = () => undefined;
    const slow = () => new Promise<string>((resolve) => (release = resolve));
    const t = pollerWith([slow, ok("b")]);
    t.poller.start();
    await t.clock.advance(4000);
    expect(t.fetch).toHaveBeenCalledTimes(1);
    release("a");
    await t.clock.advance(0);
    expect(t.answers).toEqual([["a", 4000]]);
    await t.clock.advance(POLL_MS);
    expect(t.fetch).toHaveBeenCalledTimes(2);
  });

  it("cancels a request that has not answered in 5 s and counts it as a failure", async () => {
    const t = pollerWith([never, ok("b")]);
    t.poller.start();
    await t.clock.advance(REQUEST_TIMEOUT_MS - 1);
    expect(t.failures).toHaveLength(0);
    await t.clock.advance(1);
    expect(t.failures).toHaveLength(1);
    expect(t.failures[0]![1]).toBe(REQUEST_TIMEOUT_MS);
    await t.clock.advance(POLL_MS);
    expect(t.answers.map((a) => a[0])).toEqual(["b"]);
  });

  it("goes on after a failure and stops when told to (a 401)", async () => {
    const t = pollerWith([() => Promise.reject(new Error("down")), ok("b"), () => Promise.reject(new Error("401"))]);
    t.poller.start();
    await t.clock.advance(0);
    expect(t.failures).toHaveLength(1);
    await t.clock.advance(POLL_MS);
    expect(t.answers.map((a) => a[0])).toEqual(["b"]);
    t.stopOn();
    await t.clock.advance(POLL_MS);
    expect(t.failures).toHaveLength(2);
    expect(t.poller.running).toBe(false);
    await t.clock.advance(60000);
    expect(t.fetch).toHaveBeenCalledTimes(3);
  });

  it("stops completely: no more requests, and an answer that arrives late is ignored", async () => {
    let release: (v: string) => void = () => undefined;
    const t = pollerWith([() => new Promise<string>((resolve) => (release = resolve))]);
    t.poller.start();
    await t.clock.advance(100);
    t.poller.stop();
    release("late");
    await t.clock.advance(60000);
    expect(t.answers).toEqual([]);
    expect(t.fetch).toHaveBeenCalledTimes(1);
  });

  it("polls at once when asked, but not while a request is out", async () => {
    const t = pollerWith([ok("a"), ok("b")]);
    t.poller.start();
    await t.clock.advance(0);
    t.poller.pollNow();
    await t.clock.advance(0);
    expect(t.answers.map((a) => a[0])).toEqual(["a", "b"]);
    const slow = pollerWith([never]);
    slow.poller.start();
    slow.poller.pollNow();
    expect(slow.fetch).toHaveBeenCalledTimes(1);
  });

  it("can be started again after it was stopped", async () => {
    const t = pollerWith([ok("a"), ok("b")]);
    t.poller.start();
    await t.clock.advance(0);
    t.poller.stop();
    t.poller.start();
    await t.clock.advance(0);
    expect(t.answers.map((a) => a[0])).toEqual(["a", "b"]);
  });
});
