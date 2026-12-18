// The part of the PulseGuard API the central view uses (docs/openapi.yaml). Written by hand and
// kept small; the real backend is what the Playwright suite checks it against.

export type Role = "NURSE" | "PHYSICIAN" | "TECHNICIAN" | "ADMIN";
export type Parameter = "PR" | "SPO2" | "RR";
export type Connection = "CONNECTED" | "LOST" | "UNKNOWN";

export interface Me {
  user_id: string;
  role: Role;
  unit_ids: string[];
}

export interface Vital {
  parameter: Parameter;
  value: number | null;
  measured_at: string | null;
  stale: boolean;
  alarm_ids: string[];
}

export interface Alarm {
  id: string;
  session_id: string;
  kind: "PHYSIOLOGICAL" | "TECHNICAL";
  code: string;
  parameter?: Parameter | null;
  device_id?: string | null;
  priority: "MEDIUM" | "HIGH";
  state: "ACTIVE" | "ACKNOWLEDGED" | "RESOLVED";
  condition_cleared: boolean;
  escalated: boolean;
  started_at: string;
  acknowledged_at?: string | null;
  acknowledged_by?: string | null;
  resolved_at?: string | null;
  resolution?: string | null;
}

export interface SessionDevice {
  device_id: string;
  serial: string;
  kind: "PATIENT_MONITOR" | "PULSE_OXIMETER" | "RESPIRATION";
  connection: Connection;
  connection_since: string | null;
}

export interface OverviewSession {
  session_id: string;
  patient: { id: string; mrn: string; given_name: string; family_name: string; birth_year: number | null };
  unit_id: string;
  bed_label: string;
  vitals: Vital[];
  open_alarms: Alarm[];
  devices: SessionDevice[];
}

export interface Overview {
  server_time: string;
  sessions: OverviewSession[];
}

export interface Unit {
  id: string;
  code: string;
  name: string;
}

/** What a failed call says to the view: who is not allowed, who is not signed in, or what is wrong. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/** No answer at all: the network, a timeout or a cancelled request. */
export class NoAnswer extends Error {}

const BASE = "/api/v1";

export interface Call {
  token?: string | null;
  method?: "GET" | "POST";
  body?: unknown;
  signal?: AbortSignal;
}

export async function call<T>(path: string, options: Call = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.token) headers["Authorization"] = `Bearer ${options.token}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    const init: RequestInit = { method: options.method ?? "GET", headers };
    if (options.body !== undefined) init.body = JSON.stringify(options.body);
    if (options.signal) init.signal = options.signal;
    response = await fetch(BASE + path, init);
  } catch (error) {
    throw new NoAnswer(error instanceof Error ? error.message : "no answer");
  }
  if (!response.ok) {
    let code = "ERROR";
    let title = response.statusText;
    try {
      const problem = (await response.json()) as { code?: string; title?: string };
      code = problem.code ?? code;
      title = problem.title ?? title;
    } catch {
      /* a body that is not JSON: the status is what counts */
    }
    throw new ApiError(response.status, code, title);
  }
  return (await response.json()) as T;
}

export const login = (email: string, password: string) =>
  call<{ access_token: string; role: Role; expires_at: string }>("/auth/login", {
    method: "POST",
    body: { email, password },
  });

export const me = (token: string) => call<Me>("/auth/me", { token });
export const units = (token: string) => call<Unit[]>("/units", { token });
export const overview = (token: string, signal?: AbortSignal) =>
  call<Overview>("/overview", signal ? { token, signal } : { token });

export interface Measurement {
  seq: number;
  device_id: string;
  serial: string;
  parameter: Parameter;
  value: number;
  measured_at: string;
}

/** A group of readings in an equal time slice; min and max keep a short spike visible. */
export interface Bucket {
  start: string;
  end: string;
  count: number;
  min: number;
  max: number;
  mean: number;
}

export interface History {
  parameter: Parameter;
  start: string;
  end: string;
  downsampled: boolean;
  total: number;
  items: (Measurement | Bucket)[];
  next_cursor: string | null;
}

export const acknowledge = (token: string, alarmId: string) =>
  call<Alarm>(`/alarms/${alarmId}/acknowledge`, { token, method: "POST" });

export const history = (
  token: string,
  sessionId: string,
  parameter: Parameter,
  from: Date,
  to: Date,
  maxPoints: number,
  signal?: AbortSignal,
) => {
  const query = new URLSearchParams({
    parameter,
    from: from.toISOString(),
    to: to.toISOString(),
    max_points: String(maxPoints),
  });
  const path = `/sessions/${sessionId}/measurements?${query.toString()}`;
  return call<History>(path, signal ? { token, signal } : { token });
};
