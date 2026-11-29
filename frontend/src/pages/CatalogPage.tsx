import { useCallback, useEffect, useMemo, useState } from "react";
import { killRun, listCapabilities, listRuns } from "../api";
import { StatusBadge } from "../components/StatusBadge";
import type { CapabilityDTO, RunListResponseDTO } from "../models";
import { formatUtcTimestamp, getErrorMessage } from "../schema";

const BUILDING_POLL_INTERVAL_MS = 2500;

export interface CatalogPageProps {
  refreshKey: number;
}

export function CatalogPage({ refreshKey }: CatalogPageProps) {
  const [capabilities, setCapabilities] = useState<CapabilityDTO[]>([]);
  const [capsLoading, setCapsLoading] = useState(true);
  const [capsError, setCapsError] = useState<string | null>(null);

  const [runsData, setRunsData] = useState<RunListResponseDTO | null>(null);
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [killingJobId, setKillingJobId] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [selectedTag, setSelectedTag] = useState("");

  const loadCapabilities = useCallback(async (signal?: AbortSignal): Promise<void> => {
    try {
      const items = await listCapabilities(signal);
      setCapabilities(items);
      setCapsError(null);
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setCapsError(getErrorMessage(err, "Failed to load capabilities."));
    } finally {
      setCapsLoading(false);
    }
  }, []);

  const loadRuns = useCallback(async (signal?: AbortSignal): Promise<void> => {
    try {
      const data = await listRuns(signal);
      setRunsData(data);
      setRunsError(null);
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setRunsError(getErrorMessage(err, "Failed to load runs."));
    } finally {
      setRunsLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setCapsLoading(true);
    setRunsLoading(true);
    void loadCapabilities(controller.signal);
    void loadRuns(controller.signal);
    return () => {
      controller.abort();
    };
  }, [refreshKey, loadCapabilities, loadRuns]);

  const hasBuildingCapability = useMemo(
    () => capabilities.some((cap) => cap.build_status === "building"),
    [capabilities],
  );

  useEffect(() => {
    if (!hasBuildingCapability) {
      return undefined;
    }
    const timerId = window.setInterval(() => {
      void loadCapabilities();
    }, BUILDING_POLL_INTERVAL_MS);
    return () => {
      window.clearInterval(timerId);
    };
  }, [hasBuildingCapability, loadCapabilities]);

  const availableTags = useMemo(() => {
    const tagSet = new Set<string>();
    for (const cap of capabilities) {
      for (const tag of cap.tags) {
        tagSet.add(tag);
      }
    }
    return Array.from(tagSet).sort((a, b) => a.localeCompare(b));
  }, [capabilities]);

  const filteredCapabilities = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    const sorted = [...capabilities].sort((a, b) => {
      const timeDiff = Date.parse(b.updated_at) - Date.parse(a.updated_at);
      return Number.isNaN(timeDiff) ? 0 : timeDiff;
    });

    return sorted.filter((cap) => {
      if (selectedTag !== "" && !cap.tags.includes(selectedTag)) {
        return false;
      }
      if (query === "") {
        return true;
      }
      const haystack = [cap.id, cap.title, cap.description, cap.author, ...cap.tags]
        .join(" ")
        .toLowerCase();
      return haystack.includes(query);
    });
  }, [capabilities, searchQuery, selectedTag]);

  async function handleKillRun(jobId: string, isQueued: boolean): Promise<void> {
    const prompt = isQueued ? `Cancel queued job ${jobId}?` : `Kill running job ${jobId}?`;
    if (!window.confirm(prompt)) {
      return;
    }
    setKillingJobId(jobId);
    setRunsError(null);
    try {
      await killRun(jobId);
      await loadRuns();
    } catch (err: unknown) {
      setRunsError(
        getErrorMessage(err, `Failed to ${isQueued ? "cancel" : "kill"} run ${jobId}.`),
      );
    } finally {
      setKillingJobId(null);
    }
  }

  const activeRuns = useMemo(
    () =>
      (runsData?.items ?? []).filter((run) => run.status === "running" || run.status === "queued"),
    [runsData],
  );
  const finishedRuns = useMemo(
    () =>
      (runsData?.items ?? []).filter((run) => run.status !== "running" && run.status !== "queued"),
    [runsData],
  );

  return (
    <div className="catalog-page">
      <section className="page-header">
        <div>
          <h1>Capability Launcher</h1>
          <p className="page-subtitle">
            Discover, configure, and run isolated Python automation packages.
          </p>
        </div>
      </section>

      <details className="runs-panel">
        <summary className="runs-panel-summary">
          <span>Runs</span>
          {runsData !== null ? (
            <span className="runs-capacity-group">
              <span className="runs-capacity">
                {String(runsData.active_count)} / {String(runsData.max_concurrent)} active
              </span>
              <span className="runs-capacity">
                {String(runsData.queued_count)} / {String(runsData.max_queued)} queued
              </span>
            </span>
          ) : (
            <span className="runs-capacity">{runsLoading ? "Loading..." : "Unavailable"}</span>
          )}
        </summary>

        <div className="runs-panel-body">
          {runsError !== null && (
            <div className="error-banner" role="alert">
              {runsError}
            </div>
          )}

          {runsData !== null && runsData.items.length === 0 ? (
            <p className="muted-note">No active or recent runs.</p>
          ) : (
            <div className="runs-sections">
              {activeRuns.length > 0 && (
                <div>
                  <h3>Active &amp; Queued Runs</h3>
                  <ul className="runs-list">
                    {activeRuns.map((run) => {
                      const isQueued = run.status === "queued";
                      return (
                        <li key={run.job_id} className="run-row">
                          <div className="run-row-main">
                            <a
                              href={`#/capabilities/${encodeURIComponent(run.capability_id)}/runs/${encodeURIComponent(run.job_id)}`}
                              className="mono-link"
                            >
                              {run.job_id}
                            </a>
                            <span className="run-capability-id">{run.capability_id}</span>
                            <StatusBadge status={run.status} live={false} />
                            <span className="run-time">
                              {formatUtcTimestamp(run.started_at ?? run.queued_at)}
                            </span>
                          </div>
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            disabled={killingJobId === run.job_id}
                            onClick={() => {
                              void handleKillRun(run.job_id, isQueued);
                            }}
                          >
                            {killingJobId === run.job_id
                              ? isQueued
                                ? "Cancelling..."
                                : "Killing..."
                              : isQueued
                                ? "Cancel"
                                : "Kill"}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}

              {finishedRuns.length > 0 && (
                <div>
                  <h3>Recent Finished Runs</h3>
                  <ul className="runs-list">
                    {finishedRuns.map((run) => (
                      <li key={run.job_id} className="run-row">
                        <div className="run-row-main">
                          <a
                            href={`#/capabilities/${encodeURIComponent(run.capability_id)}/runs/${encodeURIComponent(run.job_id)}`}
                            className="mono-link"
                          >
                            {run.job_id}
                          </a>
                          <span className="run-capability-id">{run.capability_id}</span>
                          <StatusBadge status={run.status} live={false} />
                          {run.exit_code !== null && run.exit_code !== undefined && (
                            <span className="run-exit-code">
                              exit {String(run.exit_code)}
                            </span>
                          )}
                          <span className="run-time">
                            {formatUtcTimestamp(run.started_at ?? run.queued_at)}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      </details>

      <section className="catalog-controls" aria-label="Filter capabilities">
        <div className="control-group control-search">
          <label htmlFor="catalog-search" className="sr-only">
            Search capabilities
          </label>
          <input
            id="catalog-search"
            type="search"
            className="text-input"
            placeholder="Search by title, description, ID, author, or tag..."
            value={searchQuery}
            onChange={(event) => {
              setSearchQuery(event.target.value);
            }}
          />
        </div>

        <div className="control-group control-tag">
          <label htmlFor="catalog-tag-filter" className="sr-only">
            Filter by tag
          </label>
          <select
            id="catalog-tag-filter"
            className="select-input"
            value={selectedTag}
            onChange={(event) => {
              setSelectedTag(event.target.value);
            }}
          >
            <option value="">All tags</option>
            {availableTags.map((tag) => (
              <option key={tag} value={tag}>
                {tag}
              </option>
            ))}
          </select>
        </div>

        {(searchQuery !== "" || selectedTag !== "") && (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => {
              setSearchQuery("");
              setSelectedTag("");
            }}
          >
            Clear filters
          </button>
        )}
      </section>

      {capsError !== null && (
        <div className="error-banner" role="alert">
          {capsError}
        </div>
      )}

      {capsLoading && capabilities.length === 0 ? (
        <p className="muted-note">Loading capabilities...</p>
      ) : filteredCapabilities.length === 0 ? (
        <div className="empty-state">
          <p>
            {capabilities.length === 0
              ? "No capabilities uploaded yet. Use Upload Capability to add a package."
              : "No capabilities match the current search or tag filter."}
          </p>
        </div>
      ) : (
        <div className="capability-grid">
          {filteredCapabilities.map((cap) => (
            <article key={cap.id} className="capability-card">
              <div className="card-header">
                <div className="card-title-row">
                  <h2 className="card-title">
                    <a href={`#/capabilities/${encodeURIComponent(cap.id)}`}>{cap.title}</a>
                  </h2>
                  <span className="version-pill">v{cap.version}</span>
                </div>
                <StatusBadge status={cap.build_status} />
              </div>

              <p className="card-description">
                {cap.description !== "" ? cap.description : "No description provided."}
              </p>

              {cap.tags.length > 0 && (
                <div className="tag-list">
                  {cap.tags.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      className={`tag-chip ${selectedTag === tag ? "tag-chip-active" : ""}`}
                      onClick={() => {
                        setSelectedTag((prev) => (prev === tag ? "" : tag));
                      }}
                    >
                      {tag}
                    </button>
                  ))}
                </div>
              )}

              <div className="card-footer">
                <span className="card-meta">
                  {cap.author !== "" ? `by ${cap.author}` : cap.id}
                </span>
                <span className="card-meta">{formatUtcTimestamp(cap.updated_at)}</span>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
