import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  getArtifactUrl,
  getRun,
  getRunLogUrl,
  getRunStreamUrl,
  isRunExitEventDTO,
  killRun,
  listRunArtifacts,
  sendRunStdin,
} from "../api";
import { StatusBadge } from "../components/StatusBadge";
import type { ArtifactItemDTO, RunEntity } from "../models";
import { formatBytes, formatUtcTimestamp, getErrorMessage } from "../schema";

const MAX_LOG_LINES = 2000;
const QUEUED_POLL_INTERVAL_MS = 2000;

export interface RunMonitorPageProps {
  capabilityId: string;
  jobId: string;
}

export function RunMonitorPage({ capabilityId, jobId }: RunMonitorPageProps) {
  const [run, setRun] = useState<RunEntity | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [killing, setKilling] = useState(false);

  const [logLines, setLogLines] = useState<string[]>([]);
  const [streamEnded, setStreamEnded] = useState(false);
  const [streamWarning, setStreamWarning] = useState<string | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactItemDTO[]>([]);

  const [stdinValue, setStdinValue] = useState("");
  const [sendingStdin, setSendingStdin] = useState(false);
  const [stdinClosed, setStdinClosed] = useState(false);
  const [stdinError, setStdinError] = useState<string | null>(null);

  const logPreRef = useRef<HTMLPreElement | null>(null);

  const refreshArtifacts = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      try {
        const list = await listRunArtifacts(jobId, signal);
        setArtifacts(list);
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
      }
    },
    [jobId],
  );

  const fetchRunDetails = useCallback(
    async (signal?: AbortSignal): Promise<boolean> => {
      try {
        const entity = await getRun(jobId, signal);
        setRun(entity);
        setNotFound(false);
        setLoadError(null);
        return true;
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return false;
        }
        if (err instanceof ApiError && err.status === 404) {
          setNotFound(true);
          setRun(null);
          setLoadError(err.detail);
        } else {
          setLoadError(getErrorMessage(err, "Failed to load run details."));
        }
        return false;
      } finally {
        setLoading(false);
      }
    },
    [jobId],
  );

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setNotFound(false);
    setLoadError(null);
    setActionError(null);
    setLogLines([]);
    setStreamEnded(false);
    setStreamWarning(null);
    setArtifacts([]);
    setStdinValue("");
    setSendingStdin(false);
    setStdinClosed(false);
    setStdinError(null);

    void (async () => {
      const ok = await fetchRunDetails(controller.signal);
      if (ok && !controller.signal.aborted) {
        await refreshArtifacts(controller.signal);
      }
    })();

    return () => {
      controller.abort();
    };
  }, [fetchRunDetails, refreshArtifacts]);

  const hasRun = run !== null;
  const isQueued = run?.status === "queued";

  useEffect(() => {
    if (!isQueued) {
      return undefined;
    }
    const timerId = window.setInterval(() => {
      void fetchRunDetails();
    }, QUEUED_POLL_INTERVAL_MS);
    return () => {
      window.clearInterval(timerId);
    };
  }, [isQueued, fetchRunDetails]);

  useEffect(() => {
    if (notFound || !hasRun) {
      return undefined;
    }

    const source = new EventSource(getRunStreamUrl(jobId));
    let closedByExit = false;

    source.onmessage = (event: MessageEvent<unknown>) => {
      if (typeof event.data !== "string") {
        return;
      }
      const line = event.data;
      setStreamWarning(null);
      setLogLines((prev) => {
        const next = [...prev, line];
        return next.length > MAX_LOG_LINES ? next.slice(next.length - MAX_LOG_LINES) : next;
      });
    };

    const handleExit = (event: Event): void => {
      closedByExit = true;
      if (event instanceof MessageEvent && typeof event.data === "string") {
        try {
          const parsed: unknown = JSON.parse(event.data);
          if (isRunExitEventDTO(parsed)) {
            setRun((prev) =>
              prev !== null
                ? {
                    ...prev,
                    status: parsed.status,
                    exit_code: parsed.exit_code ?? null,
                    finished_at: parsed.finished_at,
                  }
                : prev,
            );
          }
        } catch {
          void fetchRunDetails();
        }
      }
      setStreamEnded(true);
      setStreamWarning(null);
      setStdinValue("");
      source.close();
      void refreshArtifacts();
    };

    source.addEventListener("exit", handleExit);

    source.onerror = () => {
      if (closedByExit || source.readyState === EventSource.CLOSED) {
        setStreamEnded(true);
        return;
      }
      setStreamWarning("Log stream connection interrupted; waiting for reconnect...");
    };

    return () => {
      source.removeEventListener("exit", handleExit);
      source.close();
    };
  }, [jobId, notFound, hasRun, fetchRunDetails, refreshArtifacts]);

  useEffect(() => {
    const pre = logPreRef.current;
    if (pre !== null) {
      pre.scrollTop = pre.scrollHeight;
    }
  }, [logLines]);

  async function submitStdin(input: string, eof: boolean): Promise<void> {
    if (run === null || !run.interactive || run.status !== "running" || stdinClosed || sendingStdin) {
      return;
    }
    setSendingStdin(true);
    setStdinError(null);
    try {
      await sendRunStdin(run.job_id, input, eof);
      setStdinValue("");
      if (eof) {
        setStdinClosed(true);
      }
    } catch (err: unknown) {
      setStdinError(
        getErrorMessage(err, eof ? "Failed to send EOF to stdin." : "Failed to send input to stdin."),
      );
      if (err instanceof ApiError && err.status === 409) {
        setStdinClosed(true);
      }
    } finally {
      setSendingStdin(false);
    }
  }

  async function handleKill(): Promise<void> {
    if (run === null) {
      return;
    }
    const queued = run.status === "queued";
    const prompt = queued ? `Cancel queued job ${run.job_id}?` : `Kill running job ${run.job_id}?`;
    if (!window.confirm(prompt)) {
      return;
    }
    setKilling(true);
    setActionError(null);
    try {
      await killRun(run.job_id);
      await fetchRunDetails();
      await refreshArtifacts();
    } catch (err: unknown) {
      setActionError(
        getErrorMessage(err, queued ? "Failed to cancel run." : "Failed to kill run."),
      );
    } finally {
      setKilling(false);
    }
  }

  if (loading && run === null) {
    return <p className="muted-note">Loading run {jobId}...</p>;
  }

  if (notFound || run === null) {
    return (
      <section className="not-found-panel">
        <h1>Run Not Found</h1>
        <p>{loadError ?? `Run '${jobId}' was not found.`}</p>
        <div className="not-found-actions">
          <a href={`#/capabilities/${encodeURIComponent(capabilityId)}`} className="btn btn-secondary">
            Back to Capability
          </a>
          <a href="#/" className="btn btn-primary">
            Back to Catalog
          </a>
        </div>
      </section>
    );
  }

  const exitCodeLabel =
    run.exit_code !== null && run.exit_code !== undefined ? String(run.exit_code) : "—";
  const stdinDisabled = run.status !== "running" || stdinClosed || sendingStdin;

  return (
    <div className="run-monitor-page">
      <div className="breadcrumb-row">
        <a href={`#/capabilities/${encodeURIComponent(capabilityId)}`} className="back-link">
          Back to Capability
        </a>
      </div>

      <section className="run-header-card">
        <div className="run-header-top">
          <div className="run-title-block">
            <h1 className="mono">{run.job_id}</h1>
            <StatusBadge status={run.status} live />
          </div>

          <div className="run-header-actions">
            {(run.status === "running" || run.status === "queued") && (
              <button
                type="button"
                className="btn btn-danger"
                disabled={killing}
                onClick={() => {
                  void handleKill();
                }}
              >
                {killing
                  ? run.status === "queued"
                    ? "Cancelling..."
                    : "Killing..."
                  : run.status === "queued"
                    ? "Cancel"
                    : "Kill"}
              </button>
            )}
            <a
              href={getRunLogUrl(run.job_id, true)}
              download={`${run.job_id}.log`}
              className="btn btn-secondary"
            >
              Download .log
            </a>
          </div>
        </div>

        <dl className="metadata-grid">
          <div>
            <dt>Capability</dt>
            <dd className="mono">{run.capability_id}</dd>
          </div>
          <div>
            <dt>Exit Code</dt>
            <dd className="mono">{exitCodeLabel}</dd>
          </div>
          {run.queued_at !== null && run.queued_at !== undefined && (
            <div>
              <dt>Queued</dt>
              <dd>{formatUtcTimestamp(run.queued_at)}</dd>
            </div>
          )}
          <div>
            <dt>Started</dt>
            <dd>{formatUtcTimestamp(run.started_at)}</dd>
          </div>
          <div>
            <dt>Finished</dt>
            <dd>{formatUtcTimestamp(run.finished_at)}</dd>
          </div>
        </dl>

        {actionError !== null && (
          <div className="error-banner" role="alert">
            {actionError}
          </div>
        )}
      </section>

      <section className="log-section">
        <div className="section-heading-row">
          <h2>Execution Log</h2>
          <span className="muted-note">
            {streamEnded
              ? "Stream closed"
              : run.status === "queued"
                ? "Queued (waiting for worker slot)"
                : "Streaming live"}{" "}
            (showing up to {String(MAX_LOG_LINES)} lines)
          </span>
        </div>

        {streamWarning !== null && <p className="warning-note">{streamWarning}</p>}

        <pre ref={logPreRef} className="log-viewer" aria-label="Execution log output">
          {logLines.length > 0
            ? logLines.join("\n")
            : run.status === "queued"
              ? "Queued — waiting for an available execution slot..."
              : "Waiting for output..."}
        </pre>

        {run.interactive && (
          <form
            className="stdin-bar"
            onSubmit={(event) => {
              event.preventDefault();
              void submitStdin(stdinValue, false);
            }}
          >
            <label htmlFor="run-stdin-input" className="sr-only">
              Standard input
            </label>
            <input
              id="run-stdin-input"
              type="text"
              className="text-input stdin-input"
              value={stdinValue}
              onChange={(e) => {
                setStdinValue(e.target.value);
              }}
              placeholder={
                run.status === "queued"
                  ? "Run queued (stdin available once running)"
                  : run.status !== "running"
                    ? "Run finished (stdin closed)"
                    : stdinClosed
                      ? "EOF sent (stdin closed)"
                      : "Type input and press Enter to send to stdin..."
              }
              disabled={stdinDisabled}
            />
            <button
              type="submit"
              className="btn btn-primary"
              disabled={stdinDisabled}
            >
              Send
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={stdinDisabled}
              onClick={() => {
                void submitStdin("", true);
              }}
            >
              Send EOF
            </button>
          </form>
        )}

        {stdinError !== null && (
          <div className="error-banner" role="alert">
            {stdinError}
          </div>
        )}
      </section>

      <section className="artifacts-section">
        <h2>Output Artifacts</h2>
        {artifacts.length === 0 ? (
          <p className="muted-note">No output artifacts generated yet.</p>
        ) : (
          <ul className="artifacts-list">
            {artifacts.map((artifact) => (
              <li key={artifact.path} className="artifact-row">
                <a
                  href={getArtifactUrl(run.job_id, artifact.path)}
                  download
                  className="mono-link"
                >
                  {artifact.path}
                </a>
                <span className="artifact-size">{formatBytes(artifact.size_bytes)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
