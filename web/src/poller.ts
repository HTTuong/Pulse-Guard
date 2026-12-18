// The polling of ADR-005, with nothing in it that knows about React or the browser's timers, so
// that a test can drive it with a fake clock.

export const POLL_MS = 2000;
export const REQUEST_TIMEOUT_MS = 5000;
export const NO_ANSWER_MS = 10000;

/** Values are current only while the last good answer is younger than 10 s (REQ-VIEW-04). */
export function valuesAreCurrent(lastAnswerAt: number | null, now: number): boolean {
  return lastAnswerAt !== null && now - lastAnswerAt < NO_ANSWER_MS;
}

export interface Clock {
  now(): number;
  setTimeout(run: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
}

export const realClock: Clock = {
  now: () => Date.now(),
  setTimeout: (run, ms) => setTimeout(run, ms),
  clearTimeout: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

export interface PollerOptions<T> {
  /** One request. It must stop when the signal aborts. */
  fetch: (signal: AbortSignal) => Promise<T>;
  onAnswer: (value: T, at: number) => void;
  /** Called for each failure; return "stop" to end the polling (a 401 does). */
  onFailure: (error: unknown, at: number) => "stop" | "go on";
  clock?: Clock;
  intervalMs?: number;
  timeoutMs?: number;
}

export interface Poller {
  start(): void;
  stop(): void;
  /** Poll now, unless a request is already out. For when the page becomes visible again. */
  pollNow(): void;
  readonly running: boolean;
}

export function createPoller<T>(options: PollerOptions<T>): Poller {
  const clock = options.clock ?? realClock;
  const interval = options.intervalMs ?? POLL_MS;
  const timeout = options.timeoutMs ?? REQUEST_TIMEOUT_MS;
  let running = false;
  let waiting: unknown = null;
  let outstanding: AbortController | null = null;
  let generation = 0;

  function schedule(): void {
    if (!running) return;
    waiting = clock.setTimeout(poll, interval);
  }

  function poll(): void {
    if (!running || outstanding) return;
    if (waiting !== null) clock.clearTimeout(waiting);
    waiting = null;
    const mine = ++generation;
    const controller = new AbortController();
    outstanding = controller;
    const cutoff = clock.setTimeout(() => controller.abort(), timeout);
    options.fetch(controller.signal).then(
      (value) => {
        clock.clearTimeout(cutoff);
        if (mine !== generation || !running) return;
        outstanding = null;
        options.onAnswer(value, clock.now());
        schedule();
      },
      (error: unknown) => {
        clock.clearTimeout(cutoff);
        if (mine !== generation || !running) return;
        outstanding = null;
        if (options.onFailure(error, clock.now()) === "stop") {
          running = false;
          return;
        }
        schedule();
      },
    );
  }

  return {
    start() {
      if (running) return;
      running = true;
      poll();
    },
    stop() {
      running = false;
      generation++;
      if (waiting !== null) clock.clearTimeout(waiting);
      waiting = null;
      outstanding?.abort();
      outstanding = null;
    },
    pollNow() {
      if (running && !outstanding) poll();
    },
    get running() {
      return running;
    },
  };
}
