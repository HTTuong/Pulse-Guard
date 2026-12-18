// The trend chart's arithmetic, without React or the DOM (tested in trend.test.ts).

import type { Bucket, History, Measurement, Parameter } from "./api";

export interface Point {
  /** milliseconds since epoch */
  t: number;
  mean: number;
  min: number;
  max: number;
}

export const isBucket = (item: Measurement | Bucket): item is Bucket => "mean" in item;

/** Raw readings become points with min = max = value; a bucket sits at the middle of its time slice. */
export function toPoints(history: History): Point[] {
  return history.items.map((item) =>
    isBucket(item)
      ? { t: (Date.parse(item.start) + Date.parse(item.end)) / 2, mean: item.mean, min: item.min, max: item.max }
      : { t: Date.parse(item.measured_at), mean: item.value, min: item.value, max: item.value },
  );
}

/** A fixed, sensible vertical range for each parameter, widened when the data goes outside it. */
const BASE_RANGE: Record<Parameter, [number, number]> = { PR: [40, 160], SPO2: [80, 100], RR: [0, 40] };

export function yRange(parameter: Parameter, points: Point[]): [number, number] {
  let [low, high] = BASE_RANGE[parameter];
  for (const p of points) {
    low = Math.min(low, Math.floor(p.min));
    high = Math.max(high, Math.ceil(p.max));
  }
  return [low, high];
}

export interface Geometry {
  width: number;
  height: number;
  pad: { left: number; right: number; top: number; bottom: number };
}

export interface Drawn {
  /** the mean line; gaps in the data (a missing stretch longer than `gapMs`) start a new segment */
  lines: string[];
  /** the min..max band, one closed path for each segment, empty when every point is a raw reading */
  bands: string[];
  yTicks: { y: number; label: string }[];
  xTicks: { x: number; label: string }[];
  /** where alarms started on the same time line (REQ-VIEW-03); only those inside the axis */
  marks: { x: number; priority: string; label: string }[];
}

export interface AlarmMark {
  t: number;
  priority: string;
  label: string;
}

const num = (v: number) => v.toFixed(1);

/**
 * Pixel paths for the chart. `from` and `to` (ms) are the whole time axis, so a patient with no
 * readings in the last minute shows a line that stops, not one stretched over the whole width.
 */
export function layout(
  parameter: Parameter,
  points: Point[],
  from: number,
  to: number,
  geometry: Geometry,
  gapMs: number,
  alarmMarks: AlarmMark[] = [],
): Drawn {
  const { width, height, pad } = geometry;
  const [low, high] = yRange(parameter, points);
  const x = (t: number) => pad.left + ((t - from) / Math.max(1, to - from)) * (width - pad.left - pad.right);
  const y = (v: number) => pad.top + (1 - (v - low) / Math.max(1, high - low)) * (height - pad.top - pad.bottom);

  const segments: Point[][] = [];
  for (const p of points) {
    const last = segments[segments.length - 1];
    const before = last?.[last.length - 1];
    if (last && before && p.t - before.t <= gapMs) last.push(p);
    else segments.push([p]);
  }
  const lines = segments.map((segment) =>
    segment.map((p, i) => `${i === 0 ? "M" : "L"}${num(x(p.t))},${num(y(p.mean))}`).join(" "),
  );
  const bands = segments
    .filter((segment) => segment.length > 1 && segment.some((p) => p.max > p.min))
    .map((segment) => {
      const top = segment.map((p, i) => `${i === 0 ? "M" : "L"}${num(x(p.t))},${num(y(p.max))}`);
      const bottom = [...segment].reverse().map((p) => `L${num(x(p.t))},${num(y(p.min))}`);
      return `${top.join(" ")} ${bottom.join(" ")} Z`;
    });

  const step = (high - low) / 4;
  const yTicks = [0, 1, 2, 3, 4].map((i) => {
    const value = low + i * step;
    return { y: y(value), label: String(Math.round(value)) };
  });
  const xTicks = [0, 0.5, 1].map((f) => {
    const t = from + f * (to - from);
    const minutesAgo = Math.round((to - t) / 60000);
    return { x: x(t), label: minutesAgo === 0 ? "now" : `-${minutesAgo} min` };
  });
  const marks = alarmMarks
    .filter((m) => m.t >= from && m.t <= to)
    .map((m) => ({ x: x(m.t), priority: m.priority, label: m.label }));
  return { lines, bands, yTicks, xTicks, marks };
}
