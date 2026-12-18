import { useCallback, useEffect, useState } from "react";

import { ApiError, login, me, type Me } from "./api";
import { Dashboard } from "./Dashboard";

const KEY = "pulseguard.token";

// The token lives in sessionStorage: it ends with the tab, and is not shared with other tabs.
function stored(): string | null {
  try {
    return sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}
function keep(token: string | null): void {
  try {
    if (token) sessionStorage.setItem(KEY, token);
    else sessionStorage.removeItem(KEY);
  } catch {
    /* storage may be blocked; the person signs in again next time */
  }
}

export function App() {
  const [token, setToken] = useState<string | null>(stored);
  const [user, setUser] = useState<Me | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const signOut = useCallback((why?: string) => {
    keep(null);
    setToken(null);
    setUser(null);
    setNotice(why ?? null);
  }, []);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    me(token).then(
      (found) => {
        if (!cancelled) setUser(found);
      },
      (error: unknown) => {
        if (!cancelled && error instanceof ApiError && error.status === 401) {
          signOut("Your sign-in has ended. Please sign in again.");
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [token, signOut]);

  if (!token) {
    return (
      <Login
        notice={notice}
        onSignedIn={(t) => {
          keep(t);
          setNotice(null);
          setToken(t);
        }}
      />
    );
  }
  if (!user) return <p className="loading">Loading</p>;
  return (
    <Dashboard
      token={token}
      user={user}
      onSignOut={() => signOut()}
      onSessionEnded={() => signOut("Your sign-in has ended. Please sign in again.")}
    />
  );
}

function Login(props: { notice: string | null; onSignedIn: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const answer = await login(email, password);
      props.onSignedIn(answer.access_token);
    } catch (problem) {
      // The same words for a wrong email and a wrong password, as the backend does.
      setError(
        problem instanceof ApiError && problem.status === 401
          ? "The email or the password is not right."
          : "The server did not answer. Try again in a moment.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <h1>PulseGuard</h1>
      <p className="muted">Central monitoring</p>
      {props.notice && <p role="status" className="notice">{props.notice}</p>}
      <form onSubmit={submit}>
        <label>
          Email
          <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit" disabled={busy}>Sign in</button>
      </form>
    </main>
  );
}
