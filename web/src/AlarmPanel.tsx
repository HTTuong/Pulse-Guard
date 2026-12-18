import { useState } from "react";

import { acknowledge, type Role } from "./api";
import { ackOutcome, canAcknowledge, type PanelRow } from "./alarms";

interface Props {
  token: string;
  role: Role;
  rows: PanelRow[];
  /** poll at once after an acknowledge, so the list shows what the server now says */
  onChanged: () => void;
  onSelect: (sessionId: string) => void;
}

export function AlarmPanel({ token, role, rows, onChanged, onSelect }: Props) {
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function acknowledgeAlarm(row: PanelRow) {
    setBusy(row.alarm.id);
    setMessage(null);
    let outcome;
    try {
      await acknowledge(token, row.alarm.id);
      outcome = ackOutcome(null);
    } catch (error) {
      outcome = ackOutcome(error);
    }
    setBusy(null);
    if (outcome.kind !== "done") setMessage(outcome.text);
    onChanged();
  }

  const open = rows.filter((r) => r.needsAction).length;
  return (
    <aside className="alarms" aria-label="Alarms" data-testid="alarm-panel">
      <h2>
        Alarms{" "}
        <span className="muted" data-testid="alarm-summary">
          {rows.length === 0 ? "none open" : `${open} to acknowledge, ${rows.length - open} acknowledged`}
        </span>
      </h2>
      {message && (
        <p role="status" className="notice" data-testid="alarm-message">
          {message}
        </p>
      )}
      <ul>
        {rows.map((row) => (
          <li
            key={row.alarm.id}
            className={`alarm ${row.alarm.priority.toLowerCase()} ${row.alarm.state.toLowerCase()}`}
            data-testid="alarm-row"
            data-code={row.alarm.code}
            data-state={row.alarm.state}
            data-priority={row.alarm.priority}
            data-bed={row.bed}
          >
            <span className="priority" data-testid="alarm-priority">{row.alarm.priority}</span>
            <button type="button" className="link" onClick={() => onSelect(row.sessionId)}>
              {row.bed} · {row.patient}
            </button>
            <span className="what" data-testid="alarm-text">
              {row.text}
              {row.alarm.escalated ? " (escalated)" : ""}
              {row.alarm.condition_cleared ? " · condition has ended" : ""}
            </span>
            <span className="state" data-testid="alarm-state">{row.alarm.state.toLowerCase()}</span>
            {canAcknowledge(role, row.alarm) && (
              <button
                type="button"
                data-testid="acknowledge"
                disabled={busy === row.alarm.id}
                onClick={() => void acknowledgeAlarm(row)}
              >
                Acknowledge
              </button>
            )}
          </li>
        ))}
      </ul>
    </aside>
  );
}
