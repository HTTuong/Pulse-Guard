import { useEffect, useState } from "react";

import { units as loadUnits, type Me, type OverviewSession, type Unit } from "./api";
import { AlarmPanel } from "./AlarmPanel";
import { deviceViews, panelRows } from "./alarms";
import { ago, bannerFor, groupByUnit, patientName, viewOfVital, type VitalView } from "./model";
import { TrendChart } from "./TrendChart";
import { valuesAreCurrent } from "./poller";
import { useOverview } from "./useOverview";

const CAN_VIEW = new Set(["NURSE", "PHYSICIAN"]);

interface Props {
  token: string;
  user: Me;
  onSignOut: () => void;
  onSessionEnded: () => void;
}

export function Dashboard(props: Props) {
  const { user } = props;
  const [unitList, setUnitList] = useState<Unit[]>([]);

  useEffect(() => {
    let cancelled = false;
    loadUnits(props.token).then(
      (found) => !cancelled && setUnitList(found),
      () => undefined, // the headings fall back to "?"; the poll tells the story
    );
    return () => {
      cancelled = true;
    };
  }, [props.token]);

  // An admin works on every unit; the others on the units of their account.
  const mine = unitList.filter((u) => user.role === "ADMIN" || user.unit_ids.includes(u.id));
  return (
    <div className="shell">
      <header>
        <h1>PulseGuard central view</h1>
        <div className="who" data-testid="who">
          <span data-testid="role">{user.role.toLowerCase()}</span>
          <span data-testid="units">{mine.map((u) => u.code).join(", ") || "no unit"}</span>
          <button type="button" onClick={props.onSignOut}>Sign out</button>
        </div>
      </header>
      {CAN_VIEW.has(user.role) ? (
        <Overview {...props} unitList={unitList} />
      ) : (
        <p role="alert" className="no-access" data-testid="no-access">
          The central view is for nurses and physicians. Your role ({user.role.toLowerCase()}) has no patients
          to show.
        </p>
      )}
    </div>
  );
}

function Overview({ token, user, onSessionEnded, unitList }: Props & { unitList: Unit[] }) {
  const state = useOverview(token, onSessionEnded);
  const [selected, setSelected] = useState<string | null>(null);

  if (state.forbidden) {
    return <p role="alert" className="no-access" data-testid="no-access">This role has no central view.</p>;
  }

  const current = valuesAreCurrent(state.lastAnswerAt, state.now);
  const banner = bannerFor(state.lastAnswerAt, state.now);
  const groups = state.snapshot ? groupByUnit(state.snapshot.sessions, unitList) : [];
  const rows = state.snapshot ? panelRows(state.snapshot.sessions) : [];
  const chosen = state.snapshot?.sessions.find((s) => s.session_id === selected) ?? null;

  return (
    <main>
      <div className="status-line">
        <span data-testid="updated">Updated {ago(state.lastAnswerAt, state.now)}</span>
        <span data-testid="count">{state.snapshot ? `${state.snapshot.sessions.length} patients` : ""}</span>
      </div>
      {banner.kind === "no-answer" && (
        <p role="alert" className="banner" data-testid="banner">{banner.text}</p>
      )}
      {state.snapshot && state.snapshot.sessions.length === 0 && (
        <p className="muted" data-testid="empty">No patients in your units.</p>
      )}
      <AlarmPanel token={token} role={user.role} rows={rows} onChanged={state.refresh} onSelect={setSelected} />
      {groups.map((group) => (
        <section key={group.unitId} aria-label={`Unit ${group.unitCode}`} data-testid={`unit-${group.unitCode}`}>
          <h2>
            {group.unitCode} <span className="muted">{group.unitName}</span>
          </h2>
          <div className="cards">
            {group.sessions.map((session) => (
              <PatientCard
                key={session.session_id}
                session={session}
                current={current}
                now={state.now}
                selected={session.session_id === selected}
                onSelect={() => setSelected(session.session_id)}
              />
            ))}
          </div>
        </section>
      ))}
      {chosen && (
        <section className="trends" aria-label={`Trends for ${patientName(chosen)}`} data-testid="trends">
          <h2>
            Trends: {chosen.bed_label} · {patientName(chosen)}{" "}
            <button type="button" className="link" onClick={() => setSelected(null)}>Close</button>
          </h2>
          <div className="trend-grid">
            {(["PR", "SPO2", "RR"] as const).map((parameter) => (
              <TrendChart key={`${chosen.session_id}-${parameter}`} token={token} sessionId={chosen.session_id} parameter={parameter} alarms={chosen.open_alarms} />
            ))}
          </div>
        </section>
      )}
    </main>
  );
}

interface CardProps {
  session: OverviewSession;
  current: boolean;
  now: number;
  selected: boolean;
  onSelect: () => void;
}

function PatientCard({ session, current, now, selected, onSelect }: CardProps) {
  // The red badge is for what still needs a person (O-3); alarms somebody has acknowledged are
  // grey, so a card does not look like an emergency after the nurse has dealt with it.
  const active = session.open_alarms.filter((a) => a.state === "ACTIVE").length;
  const acknowledged = session.open_alarms.length - active;
  return (
    <article className={`card${selected ? " selected" : ""}`} data-testid="patient-card" data-bed={session.bed_label}>
      <header>
        <span className="bed" data-testid="bed">{session.bed_label}</span>
        <button type="button" className="link name" data-testid="name" onClick={onSelect}>
          {patientName(session)}
        </button>
        {active > 0 && (
          <span className="alarm-count" data-testid="alarm-count">
            {active} {active === 1 ? "alarm" : "alarms"}
          </span>
        )}
        {acknowledged > 0 && (
          <span className="alarm-count acknowledged" data-testid="alarm-count-acknowledged">
            {acknowledged} acknowledged
          </span>
        )}
      </header>
      <div className="vitals">
        {session.vitals.map((vital) => (
          <VitalTile key={vital.parameter} view={viewOfVital(vital, current)} />
        ))}
      </div>
      <ul className="devices" data-testid="devices">
        {deviceViews(session.devices, now).map((d) => (
          <li
            key={d.deviceId}
            className={d.alert ? "device lost" : "device"}
            data-testid={`device-${d.serial}`}
            data-connection={d.connection}
          >
            <span className="dot" aria-hidden="true">{d.alert ? "✕" : d.connection === "CONNECTED" ? "●" : "○"}</span>
            <span>{d.kindText} <span className="serial">{d.serial}</span></span>
            <span className="conn" data-testid="connection">{d.text}</span>
          </li>
        ))}
      </ul>
    </article>
  );
}

function VitalTile({ view }: { view: VitalView }) {
  return (
    <div
      className={`vital ${view.state}`}
      data-testid={`vital-${view.parameter}`}
      data-state={view.state}
      title={view.why ?? ""}
    >
      <span className="label">{view.label}</span>
      <span className="value" data-testid="value">{view.text}</span>
      <span className="unit">{view.unit}</span>
      {view.state === "not-current" && <span className="why" data-testid="why">not current</span>}
    </div>
  );
}
