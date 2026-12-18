import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, overview, type Overview } from "./api";
import { createPoller, type Poller } from "./poller";

export interface OverviewState {
  snapshot: Overview | null;
  /** when the last good answer came, by this browser's clock (the 10 s rule is about silence) */
  lastAnswerAt: number | null;
  /** this browser's clock, moved on every second so that "10 s without an answer" shows by itself */
  now: number;
  /** 403: the signed-in role has no central view */
  forbidden: boolean;
  /** the last request failed (the old snapshot stays) */
  failing: boolean;
}

/**
 * Polls GET /overview as ADR-005 says. `onSignedOut` is called for a 401 (the token ended).
 * The page polls only while it is visible, and at once when it becomes visible again.
 */
export function useOverview(token: string, onSignedOut: () => void): OverviewState & { refresh: () => void } {
  const [state, setState] = useState<OverviewState>({
    snapshot: null,
    lastAnswerAt: null,
    now: Date.now(),
    forbidden: false,
    failing: false,
  });
  const signedOut = useRef(onSignedOut);
  signedOut.current = onSignedOut;

  const poller = useRef<Poller | null>(null);

  const startPolling = useCallback(() => {
    poller.current = createPoller<Overview>({
      fetch: (signal) => overview(token, signal),
      onAnswer: (snapshot, at) =>
        setState((s) => ({ ...s, snapshot, lastAnswerAt: at, now: at, forbidden: false, failing: false })),
      onFailure: (error, at) => {
        if (error instanceof ApiError && error.status === 401) {
          signedOut.current();
          return "stop";
        }
        if (error instanceof ApiError && error.status === 403) {
          setState((s) => ({ ...s, forbidden: true, now: at }));
          return "stop";
        }
        setState((s) => ({ ...s, failing: true, now: at }));
        return "go on";
      },
    });
    poller.current.start();
  }, [token]);

  useEffect(() => {
    startPolling();
    const tick = setInterval(() => setState((s) => ({ ...s, now: Date.now() })), 1000);
    const visibility = () => {
      if (document.visibilityState === "visible") {
        if (poller.current?.running) poller.current.pollNow();
      } else {
        poller.current?.stop();
      }
      if (document.visibilityState === "visible" && !poller.current?.running) startPolling();
    };
    document.addEventListener("visibilitychange", visibility);
    return () => {
      poller.current?.stop();
      clearInterval(tick);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [startPolling]);

  const refresh = useCallback(() => poller.current?.pollNow(), []);
  return { ...state, refresh };
}
