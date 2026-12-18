import { describe, expect, it } from "vitest";

import type { Bucket, History, Measurement } from "./api";
import { layout, toPoints, yRange } from "./trend";

const G = { width: 400, height: 100, pad: { left: 0, right: 0, top: 0, bottom: 0 } };
const reading = (second: number, value: number): Measurement => ({
  seq: second,
  device_id: "d",
  serial: "SN",
  parameter: "PR",
  value,
  measured_at: new Date(Date.UTC(2026, 11, 18, 10, 0, second)).toISOString(),
});
const history = (items: (Measurement | Bucket)[], downsampled = false): History => ({
  parameter: "PR",
  start: "",
  end: "",
  downsampled,
  total: items.length,
  items,
  next_cursor: null,
});
const T0 = Date.UTC(2026, 11, 18, 10, 0, 0);

describe("points", () => {
  it("raw readings have min = max = value", () => {
    expect(toPoints(history([reading(0, 70)]))[0]).toMatchObject({ mean: 70, min: 70, max: 70, t: T0 });
  });
  it("a bucket sits in the middle of its slice and keeps its spike", () => {
    const bucket: Bucket = {
      start: "2026-12-18T10:00:00Z",
      end: "2026-12-18T10:00:10Z",
      count: 10,
      min: 60,
      max: 140,
      mean: 72,
    };
    expect(toPoints(history([bucket], true))[0]).toEqual({ t: T0 + 5000, mean: 72, min: 60, max: 140 });
  });
});

describe("vertical range", () => {
  it("is fixed per parameter and widened for outliers, never cut", () => {
    expect(yRange("SPO2", [])).toEqual([80, 100]);
    expect(yRange("SPO2", [{ t: 0, mean: 72, min: 70.2, max: 90 }])).toEqual([70, 100]);
    expect(yRange("PR", [{ t: 0, mean: 150, min: 150, max: 171.2 }])).toEqual([40, 172]);
  });
});

describe("layout", () => {
  it("draws a line from left to right over the whole time axis", () => {
    const points = toPoints(history([reading(0, 40), reading(10, 160)]));
    const drawn = layout("PR", points, T0, T0 + 10000, G, 20000);
    expect(drawn.lines).toEqual(["M0.0,100.0 L400.0,0.0"]);
    expect(drawn.bands).toEqual([]);
  });
  it("cuts the line where readings are missing, instead of joining across the gap", () => {
    const points = toPoints(history([reading(0, 70), reading(5, 70), reading(60, 70)]));
    const drawn = layout("PR", points, T0, T0 + 60000, G, 20000);
    expect(drawn.lines).toHaveLength(2);
  });
  it("shades min to max for buckets, so a spike is visible", () => {
    const bucket = (s: number, min: number, max: number): Bucket => ({
      start: new Date(T0 + s * 1000).toISOString(),
      end: new Date(T0 + (s + 10) * 1000).toISOString(),
      count: 5,
      min,
      max,
      mean: 70,
    });
    const points = toPoints(history([bucket(0, 60, 80), bucket(10, 60, 150)], true));
    const drawn = layout("PR", points, T0, T0 + 20000, G, 20000);
    expect(drawn.bands).toHaveLength(1);
    expect(drawn.bands[0]).toMatch(/^M.* Z$/);
  });
  it("labels the time axis from now backwards", () => {
    const drawn = layout("PR", [], T0 - 600000, T0, G, 20000);
    expect(drawn.xTicks.map((t) => t.label)).toEqual(["-10 min", "-5 min", "now"]);
    expect(drawn.lines).toEqual([]);
  });
});

describe("alarms on the same time line (REQ-VIEW-03)", () => {
  it("places an alarm at its start time and leaves out one outside the axis", () => {
    const marks = [
      { t: T0 + 5000, priority: "HIGH", label: "Pulse rate too high" },
      { t: T0 - 1000, priority: "MEDIUM", label: "before the axis" },
    ];
    const drawn = layout("PR", [], T0, T0 + 10000, G, 20000, marks);
    expect(drawn.marks).toEqual([{ x: 200, priority: "HIGH", label: "Pulse rate too high" }]);
  });
});
