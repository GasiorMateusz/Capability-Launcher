import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  deleteCapability,
  getCapability,
  getCapabilityExportUrl,
  startRun,
} from "../api";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { ParameterForm } from "../components/ParameterForm";
import { StatusBadge } from "../components/StatusBadge";
import { UploadDialog } from "../components/UploadDialog";
import type { CapabilityDTO } from "../models";
import { formatUtcTimestamp, getErrorMessage } from "../schema";

const DETAIL_POLL_INTERVAL_MS = 2000;

export interface CapabilityDetailPageProps {
  capabilityId: string;
  refreshKey: number;
  onNavigate: (hash: string) => void;
}

export function CapabilityDetailPage({
  capabilityId,
  refreshKey,
  onNavigate,
}: CapabilityDetailPageProps) {
  const [capability, setCapability] = useState<CapabilityDTO | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [actionError, setActionError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [updateOpen, setUpdateOpen] = useState(false);

  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [copiedError, setCopiedError] = useState(false);

  const fetchDetail = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      try {
        const dto = await getCapability(capabilityId, signal);
        setCapability(dto);
        setNotFound(false);
        setLoadError(null);
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (err instanceof ApiError && err.status === 404) {
          setNotFound(true);
          setCapability(null);
          setLoadError(err.detail);
        } else {
          setLoadError(getErrorMessage(err, "Failed to load capability."));
        }
      } finally {
        setLoading(false);
      }
    },
    [capabilityId],
  );

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setNotFound(false);
    setLoadError(null);
    setActionError(null);
    setLaunchError(null);
    void fetchDetail(controller.signal);
    return () => {
      controller.abort();
    };
  }, [fetchDetail, refreshKey]);

  const isBuilding = capability?.build_status === "building";

  useEffect(() => {
    if (!isBuilding) {
      return undefined;
    }
    const timerId = window.setInterval(() => {
      void fetchDetail();
    }, DETAIL_POLL_INTERVAL_MS);
    return () => {
      window.clearInterval(timerId);
    };
  }, [isBuilding, fetchDetail]);

  async function handleDelete(): Promise<void> {
    if (capability === null) {
      return;
    }
    if (!window.confirm(`Delete capability "${capability.title}" (${capability.id})?`)) {
      return;
    }
    setDeleting(true);
    setActionError(null);
    try {
      await deleteCapability(capability.id);
      onNavigate("#/");
    } catch (err: unknown) {
      setActionError(getErrorMessage(err, "Failed to delete capability."));
    } finally {
      setDeleting(false);
    }
  }

  async function handleRunSubmit(
    params: Record<string, unknown>,
    files: Record<string, File>,
  ): Promise<void> {
    if (capability === null) {
      return;
    }
    setLaunching(true);
    setLaunchError(null);
    try {
      const run = await startRun(capability.id, params, files);
      onNavigate(
        `#/capabilities/${encodeURIComponent(capability.id)}/runs/${encodeURIComponent(run.job_id)}`,
      );
    } catch (err: unknown) {
      setLaunchError(getErrorMessage(err, "Failed to start run."));
    } finally {
      setLaunching(false);
    }
  }

  async function handleCopyBuildError(text: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedError(true);
      window.setTimeout(() => {
        setCopiedError(false);
      }, 2000);
    } catch {
      setCopiedError(false);
    }
  }

  if (loading && capability === null) {
    return <p className="muted-note">Loading capability...</p>;
  }

  if (notFound || capability === null) {
    return (
      <section className="not-found-panel">
        <h1>Capability Not Found</h1>
        <p>{loadError ?? `Capability '${capabilityId}' was not found.`}</p>
        <a href="#/" className="btn btn-primary">
          Back to Catalog
        </a>
      </section>
    );
  }

  const buildErrorText =
    capability.build_error !== undefined &&
    capability.build_error !== null &&
    capability.build_error.trim() !== ""
      ? capability.build_error
      : "Build failed with no diagnostic output.";

  return (
    <div className="detail-page">
      <div className="breadcrumb-row">
        <a href="#/" className="back-link">
          Back to Catalog
        </a>
      </div>

      <section className="detail-header-card">
        <div className="detail-title-bar">
          <div>
            <div className="detail-title-line">
              <h1>{capability.title}</h1>
              <span className="version-pill">v{capability.version}</span>
              <StatusBadge status={capability.build_status} live />
            </div>
            <p className="detail-description">
              {capability.description !== "" ? capability.description : "No description provided."}
            </p>
          </div>

          <div className="detail-actions">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setUpdateOpen(true);
              }}
            >
              Update Package
            </button>
            <a
              href={getCapabilityExportUrl(capability.id)}
              download={`${capability.id}.zip`}
              className="btn btn-secondary"
            >
              Export .zip
            </a>
            <button
              type="button"
              className="btn btn-danger"
              disabled={deleting}
              onClick={() => {
                void handleDelete();
              }}
            >
              {deleting ? "Deleting..." : "Delete"}
            </button>
          </div>
        </div>

        <dl className="metadata-grid">
          <div>
            <dt>ID</dt>
            <dd className="mono">{capability.id}</dd>
          </div>
          <div>
            <dt>Author</dt>
            <dd>{capability.author !== "" ? capability.author : "—"}</dd>
          </div>
          <div>
            <dt>Entrypoint</dt>
            <dd className="mono">{capability.entrypoint}</dd>
          </div>
          <div>
            <dt>Updated</dt>
            <dd>{formatUtcTimestamp(capability.updated_at)}</dd>
          </div>
          <div>
            <dt>Tags</dt>
            <dd>
              {capability.tags.length > 0 ? (
                <div className="tag-list">
                  {capability.tags.map((tag) => (
                    <span key={tag} className="tag-chip tag-chip-static">
                      {tag}
                    </span>
                  ))}
                </div>
              ) : (
                "—"
              )}
            </dd>
          </div>
        </dl>

        {actionError !== null && (
          <div className="error-banner" role="alert">
            {actionError}
          </div>
        )}
      </section>

      <section className="build-gate-section">
        <h2>Run Configuration</h2>

        {capability.build_status === "building" && (
          <div className="building-notice" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            <span>
              Building virtual environment and installing dependencies... Execution will unlock when
              ready.
            </span>
          </div>
        )}

        {capability.build_status === "build_failed" && (
          <div className="build-failed-panel">
            <div className="build-failed-header">
              <div className="error-banner" role="alert">
                Environment build failed. Fix requirements.txt and use Update Package to rebuild.
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  void handleCopyBuildError(buildErrorText);
                }}
              >
                {copiedError ? "Copied" : "Copy Error"}
              </button>
            </div>
            <pre className="build-error-log">{buildErrorText}</pre>
          </div>
        )}

        {capability.build_status === "ready" && (
          <ErrorBoundary
            resetKey={`${capability.id}:${capability.updated_at}`}
            title="Unable to render parameter form"
          >
            <ParameterForm
              schema={capability.parameters_schema}
              submitting={launching}
              error={launchError}
              onSubmit={handleRunSubmit}
            />
          </ErrorBoundary>
        )}
      </section>

      <UploadDialog
        open={updateOpen}
        mode="update"
        onClose={() => {
          setUpdateOpen(false);
        }}
        onUploaded={(updated) => {
          setActionError(null);
          setLaunchError(null);
          if (updated.id === capability.id) {
            setCapability(updated);
          } else {
            onNavigate(`#/capabilities/${encodeURIComponent(updated.id)}`);
          }
        }}
      />
    </div>
  );
}
