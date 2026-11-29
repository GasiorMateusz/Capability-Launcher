import { useCallback, useEffect, useState } from "react";
import { getHealth } from "./api";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { UploadDialog } from "./components/UploadDialog";
import { CapabilityDetailPage } from "./pages/CapabilityDetailPage";
import { CatalogPage } from "./pages/CatalogPage";
import { RunMonitorPage } from "./pages/RunMonitorPage";

type HealthState = "checking" | "ok" | "unavailable";

type Route =
  | { kind: "catalog" }
  | { kind: "capability"; capabilityId: string }
  | { kind: "run"; capabilityId: string; jobId: string }
  | { kind: "not-found"; hash: string };

function safeDecode(segment: string): string | null {
  try {
    const decoded = decodeURIComponent(segment);
    return decoded !== "" ? decoded : null;
  } catch {
    return null;
  }
}

function parseHashRoute(rawHash: string): Route {
  const withoutHash = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  const normalized =
    withoutHash === "" || withoutHash === "/" ? "/" : withoutHash.replace(/\/+$/, "");

  if (normalized === "/") {
    return { kind: "catalog" };
  }

  const parts = normalized.split("/").filter((part) => part !== "");
  if (parts.length === 2 && parts[0] === "capabilities" && parts[1] !== undefined) {
    const capabilityId = safeDecode(parts[1]);
    if (capabilityId !== null) {
      return { kind: "capability", capabilityId };
    }
  }

  if (
    parts.length === 4 &&
    parts[0] === "capabilities" &&
    parts[1] !== undefined &&
    parts[2] === "runs" &&
    parts[3] !== undefined
  ) {
    const capabilityId = safeDecode(parts[1]);
    const jobId = safeDecode(parts[3]);
    if (capabilityId !== null && jobId !== null) {
      return { kind: "run", capabilityId, jobId };
    }
  }

  return { kind: "not-found", hash: rawHash };
}

export function App() {
  const [route, setRoute] = useState<Route>(() => parseHashRoute(window.location.hash));
  const [healthState, setHealthState] = useState<HealthState>("checking");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    const handleHashChange = (): void => {
      setRoute(parseHashRoute(window.location.hash));
    };
    window.addEventListener("hashchange", handleHashChange);
    return () => {
      window.removeEventListener("hashchange", handleHashChange);
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();

    async function checkHealth(): Promise<void> {
      try {
        await getHealth(controller.signal);
        setHealthState("ok");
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

  const navigateTo = useCallback((targetHash: string) => {
    window.location.hash = targetHash;
    setRoute(parseHashRoute(targetHash));
  }, []);

  return (
    <div className="app-shell">
      <header className="top-nav">
        <a className="brand" href="#/">
          Capability Launcher
        </a>

        <div className="top-nav-actions">
          <span className="health-pill" title="Backend health status">
            API:{" "}
            <strong className={`health-value health-${healthState}`} aria-live="polite">
              {healthState}
            </strong>
          </span>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setUploadOpen(true);
            }}
          >
            Upload Capability
          </button>
        </div>
      </header>

      <main className="main-content">
        {route.kind === "catalog" && (
          <ErrorBoundary
            resetKey={`catalog:${String(refreshKey)}`}
            title="Unable to render capability catalog"
          >
            <CatalogPage refreshKey={refreshKey} />
          </ErrorBoundary>
        )}

        {route.kind === "capability" && (
          <ErrorBoundary
            resetKey={`capability:${route.capabilityId}:${String(refreshKey)}`}
            title="Unable to render capability view"
            backHref="#/"
            backLabel="Back to Catalog"
          >
            <CapabilityDetailPage
              capabilityId={route.capabilityId}
              refreshKey={refreshKey}
              onNavigate={navigateTo}
            />
          </ErrorBoundary>
        )}

        {route.kind === "run" && (
          <ErrorBoundary
            resetKey={`run:${route.capabilityId}:${route.jobId}`}
            title="Unable to render run monitor"
            backHref={`#/capabilities/${encodeURIComponent(route.capabilityId)}`}
            backLabel="Back to Capability"
          >
            <RunMonitorPage capabilityId={route.capabilityId} jobId={route.jobId} />
          </ErrorBoundary>
        )}

        {route.kind === "not-found" && (
          <section className="not-found-panel">
            <h1>Page Not Found</h1>
            <p>
              No view matches route <code className="mono">{route.hash}</code>.
            </p>
            <a href="#/" className="btn btn-primary">
              Back to Catalog
            </a>
          </section>
        )}
      </main>

      <UploadDialog
        open={uploadOpen}
        mode="upload"
        onClose={() => {
          setUploadOpen(false);
        }}
        onUploaded={(capability) => {
          setRefreshKey((prev) => prev + 1);
          if (route.kind !== "catalog") {
            navigateTo(`#/capabilities/${encodeURIComponent(capability.id)}`);
          }
        }}
      />
    </div>
  );
}
