import { useEffect, useState } from "react";
import type { HealthResponse } from "./models";

type HealthState = "checking" | "ok" | "unavailable";

function isHealthResponse(value: unknown): value is HealthResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    value.status === "ok"
  );
}

export function App() {
  const [healthState, setHealthState] = useState<HealthState>("checking");

  useEffect(() => {
    const controller = new AbortController();

    async function checkHealth(): Promise<void> {
      try {
        const response = await fetch("/api/health", { signal: controller.signal });
        if (!response.ok) {
          setHealthState("unavailable");
          return;
        }
        const payload: unknown = await response.json();
        setHealthState(isHealthResponse(payload) ? "ok" : "unavailable");
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setHealthState("unavailable");
      }
    }

    void checkHealth();

    return () => {
      controller.abort();
    };
  }, []);

  return (
    <div className="app-shell">
      <header className="top-nav">
        <a className="brand" href="#/">
          Capability Launcher
        </a>
      </header>
      <main className="main-content">
        <h1>Capability Launcher</h1>
        <p className="health-status" aria-live="polite">
          Backend status: <strong>{healthState}</strong>
        </p>
      </main>
    </div>
  );
}
