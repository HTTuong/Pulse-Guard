// The real backend for the "real" project: tests.system.ui_world (a Python process with its own
// database, backend, patients and simulators) talked to in JSON lines, and a `vite preview` in front of
// it so that the page and /api share one origin, as in production.

import { type ChildProcess, spawn } from "node:child_process";
import { createServer } from "node:net";
import { resolve } from "node:path";
import { createInterface } from "node:readline";

export interface Credentials {
  email: string;
  password: string;
  role: string;
}

export interface World {
  /** the address of the page */
  url: string;
  users: Record<string, Credentials>;
  command: (op: Record<string, unknown>) => Promise<unknown>;
  stop: () => Promise<void>;
}

const ROOT = resolve(import.meta.dirname, "..", "..", "..");
const WEB = resolve(import.meta.dirname, "..", "..");

async function freePort(): Promise<number> {
  return await new Promise((done, fail) => {
    const server = createServer();
    server.once("error", fail);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 0;
      server.close(() => done(port));
    });
  });
}

async function waitForPage(url: string): Promise<void> {
  const until = Date.now() + 20_000;
  for (;;) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      /* not up yet */
    }
    if (Date.now() > until) throw new Error(`the page server did not come up at ${url}`);
    await new Promise((r) => setTimeout(r, 200));
  }
}

export async function startWorld(): Promise<World> {
  const python = process.env.PULSEGUARD_PYTHON ?? "python";
  const backend: ChildProcess = spawn(python, ["-m", "tests.system.ui_world"], {
    cwd: ROOT,
    stdio: ["pipe", "pipe", "inherit"],
  });
  const lines = createInterface({ input: backend.stdout! })[Symbol.asyncIterator]();
  const next = async (): Promise<Record<string, unknown>> => {
    const { value, done } = await lines.next();
    if (done) throw new Error("the world process ended");
    return JSON.parse(String(value)) as Record<string, unknown>;
  };

  const ready = (await next())["ready"] as { base_url: string; users: Record<string, Credentials> };
  const port = await freePort();
  const page: ChildProcess = spawn("node", ["node_modules/vite/bin/vite.js", "preview", "--bypass-lock"], {
    cwd: WEB,
    env: { ...process.env, PULSEGUARD_API: ready.base_url, PULSEGUARD_WEB_PORT: String(port) },
    stdio: "ignore",
  });
  const url = `http://127.0.0.1:${port}`;
  await waitForPage(url);

  // One command at a time: the world answers in the order it was asked.
  let queue: Promise<unknown> = Promise.resolve();
  const command = (op: Record<string, unknown>) => {
    const run = queue.then(async () => {
      backend.stdin!.write(JSON.stringify(op) + "\n");
      const answer = await next();
      if ("error" in answer) throw new Error(`world ${String(op["op"])}: ${String(answer["error"])}`);
      return answer["ok"];
    });
    queue = run.catch(() => undefined);
    return run;
  };

  return {
    url,
    users: ready.users,
    command,
    stop: async () => {
      page.kill();
      try {
        backend.stdin!.write('{"op":"stop"}\n');
        await Promise.race([next(), new Promise((r) => setTimeout(r, 5000))]);
      } finally {
        backend.stdin!.end();
        setTimeout(() => backend.kill(), 5000).unref();
      }
    },
  };
}
