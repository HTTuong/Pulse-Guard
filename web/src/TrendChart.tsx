import { useEffect, useState } from "react";

import { history, type History, type Parameter } from "./api";
import { LABEL_OF, UNIT_OF } from "./model";
import { alarmText } from "./alarms";
import { layout, toPoints, type AlarmMark } from "./trend";

export const TREND_MINUTES = 10;
const REFRESH_MS = 5000;
const GEOMETRY = { width: 420, height: 150, pad: { left: 36, right: 8, top: 8, bottom: 22 } };

interface Props {
  token: string;
  sessionId: string;
  parameter: Parameter;
  /** the line is cut where readings are missing for longer than this */
  gapMs?: number;
  /** alarms of this session, drawn as lines on the same time axis (REQ-VIEW-03) */
  alarms?: { code: string; priority: string; started_at: string; parameter?: Parameter | null }[];
}

type Load = { kind: "loading" } | { kind: "failed" } | { kind: "ready"; data: History; to: number };

export function TrendChart({ token, sessionId, parameter, gapMs = 20000, alarms = [] }: Props) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    const fetchOnce = async () => {
      const to = new Date();
      const from = new Date(to.getTime() - TREND_MINUTES * 60000);
      try {
        const data = await history(token, sessionId, parameter, from, to, 150, controller.signal);
        if (!cancelled) setLoad({ kind: "ready", data, to: to.getTime() });
      } catch {
        if (!cancelled) setLoad((old) => (old.kind === "ready" ? old : { kind: "failed" }));
      }
    };
    void fetchOnce();
    const timer = setInterval(() => void fetchOnce(), REFRESH_MS);
    return () => {
      cancelled = true;
      controller.abort();
      clearInterval(timer);
    };
  }, [token, sessionId, parameter]);

  const title = `${LABEL_OF[parameter]} (${UNIT_OF[parameter]}), last ${TREND_MINUTES} min`;
  if (load.kind !== "ready") {
    return (
      <figure className="trend" data-testid={`trend-${parameter}`} data-state={load.kind}>
        <figcaption>{title}</figcaption>
        <p className="muted">{load.kind === "loading" ? "Loading…" : "The history could not be loaded."}</p>
      </figure>
    );
  }
  const points = toPoints(load.data);
  const from = load.to - TREND_MINUTES * 60000;
  // A parameter's chart shows the alarms of that parameter and the technical ones (a lost sensor explains a gap).
  const marks: AlarmMark[] = alarms
    .filter((a) => !a.parameter || a.parameter === parameter)
    .map((a) => ({ t: Date.parse(a.started_at), priority: a.priority, label: alarmText({ code: a.code }) }));
  const drawn = layout(parameter, points, from, load.to, GEOMETRY, gapMs, marks);
  const { width, height, pad } = GEOMETRY;
  return (
    <figure className="trend" data-testid={`trend-${parameter}`} data-state="ready" data-points={points.length}>
      <figcaption>{title}</figcaption>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${title}: ${points.length === 0 ? "no readings" : `${load.data.total} readings`}`}
      >
        {drawn.yTicks.map((t) => (
          <g key={t.label}>
            <line x1={pad.left} x2={width - pad.right} y1={t.y} y2={t.y} className="grid" />
            <text x={pad.left - 4} y={t.y + 4} textAnchor="end" className="tick">{t.label}</text>
          </g>
        ))}
        {drawn.xTicks.map((t) => (
          <text key={t.label} x={t.x} y={height - 6} textAnchor="middle" className="tick">{t.label}</text>
        ))}
        {drawn.marks.map((m, i) => (
          <g key={`m${i}`} data-testid="trend-alarm" data-priority={m.priority}>
            <title>{m.label}</title>
            <line x1={m.x} x2={m.x} y1={pad.top} y2={height - pad.bottom} className={`mark ${m.priority.toLowerCase()}`} />
          </g>
        ))}
        {drawn.bands.map((d, i) => (
          <path key={`b${i}`} d={d} className="band" data-testid="trend-band" />
        ))}
        {drawn.lines.map((d, i) => (
          <path key={`l${i}`} d={d} className="line" data-testid="trend-line" />
        ))}
      </svg>
      {points.length === 0 && <p className="muted">No readings in this period.</p>}
      {load.data.downsampled && <p className="muted">Shaded: lowest to highest value in each time slice.</p>}
    </figure>
  );
}
