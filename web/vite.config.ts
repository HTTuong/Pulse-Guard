import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The browser talks to its own origin; /api goes to the backend, so no CORS and no backend address
// in the code. PULSEGUARD_API is the backend (default: a local uvicorn).
const api = process.env.PULSEGUARD_API ?? "http://127.0.0.1:8000";
const proxy = { "/api": { target: api, changeOrigin: false } };

export default defineConfig({
  plugins: [react()],
  server: { proxy, host: "127.0.0.1", port: 5173 },
  preview: { proxy, host: "127.0.0.1", port: Number(process.env.PULSEGUARD_WEB_PORT ?? 4173), strictPort: true },
  test: { include: ["src/**/*.test.ts"], environment: "node" },
});
