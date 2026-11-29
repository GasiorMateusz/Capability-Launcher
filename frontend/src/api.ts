import type {
  ArtifactItemDTO,
  BuildStatus,
  CapabilityDTO,
  HealthResponse,
  RunEntity,
  RunExitEventDTO,
  RunListResponseDTO,
  RunStatus,
  TerminalRunStatus,
} from "./models";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isBuildStatus(value: unknown): value is BuildStatus {
  return value === "building" || value === "ready" || value === "build_failed";
}

function isRunStatus(value: unknown): value is RunStatus {
  return (
    value === "queued" ||
    value === "running" ||
    value === "completed" ||
    value === "failed" ||
    value === "killed" ||
    value === "timed_out"
  );
}

function isTerminalRunStatus(value: unknown): value is TerminalRunStatus {
  return (
    value === "completed" ||
    value === "failed" ||
    value === "killed" ||
    value === "timed_out"
  );
}

export function isHealthResponse(value: unknown): value is HealthResponse {
  return isRecord(value) && value.status === "ok";
}

export function isCapabilityDTO(value: unknown): value is CapabilityDTO {
  if (!isRecord(value)) {
    return false;
  }
  const buildError = value.build_error;
  return (
    typeof value.id === "string" &&
    typeof value.title === "string" &&
    typeof value.description === "string" &&
    typeof value.author === "string" &&
    typeof value.entrypoint === "string" &&
    (value.interactive === undefined || typeof value.interactive === "boolean") &&
    isStringArray(value.tags) &&
    typeof value.version === "string" &&
    isBuildStatus(value.build_status) &&
    (buildError === undefined || buildError === null || typeof buildError === "string") &&
    isRecord(value.parameters_schema) &&
    typeof value.updated_at === "string"
  );
}

export function isRunEntity(value: unknown): value is RunEntity {
  if (!isRecord(value)) {
    return false;
  }
  const exitCode = value.exit_code;
  const queuedAt = value.queued_at;
  const startedAt = value.started_at;
  const finishedAt = value.finished_at;
  return (
    typeof value.job_id === "string" &&
    typeof value.capability_id === "string" &&
    isRunStatus(value.status) &&
    (value.interactive === undefined || typeof value.interactive === "boolean") &&
    (exitCode === undefined || exitCode === null || typeof exitCode === "number") &&
    (queuedAt === undefined || queuedAt === null || typeof queuedAt === "string") &&
    (startedAt === undefined || startedAt === null || typeof startedAt === "string") &&
    (finishedAt === undefined || finishedAt === null || typeof finishedAt === "string")
  );
}

export function isRunListResponseDTO(value: unknown): value is RunListResponseDTO {
  if (!isRecord(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isRunEntity) &&
    typeof value.active_count === "number" &&
    typeof value.max_concurrent === "number" &&
    typeof value.queued_count === "number" &&
    typeof value.max_queued === "number"
  );
}

export function isArtifactItemDTO(value: unknown): value is ArtifactItemDTO {
  return (
    isRecord(value) &&
    typeof value.path === "string" &&
    typeof value.size_bytes === "number"
  );
}

export function isRunExitEventDTO(value: unknown): value is RunExitEventDTO {
  if (!isRecord(value)) {
    return false;
  }
  const exitCode = value.exit_code;
  return (
    isTerminalRunStatus(value.status) &&
    (exitCode === undefined || exitCode === null || typeof exitCode === "number") &&
    typeof value.finished_at === "string"
  );
}

function formatValidationItem(item: unknown): string | null {
  if (typeof item === "string") {
    return item;
  }
  if (!isRecord(item) || typeof item.msg !== "string") {
    return null;
  }
  if (Array.isArray(item.loc)) {
    const locParts = item.loc
      .filter((part): part is string | number => typeof part === "string" || typeof part === "number")
      .filter((part) => part !== "body")
      .map((part) => String(part));
    if (locParts.length > 0) {
      return `${locParts.join(".")}: ${item.msg}`;
    }
  }
  return item.msg;
}

export function parseErrorDetail(payload: unknown, fallback: string): string {
  if (!isRecord(payload) || !("detail" in payload)) {
    return fallback;
  }
  const detail = payload.detail;
  if (typeof detail === "string") {
    return detail.trim() !== "" ? detail : fallback;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map(formatValidationItem)
      .filter((msg): msg is string => msg !== null && msg.trim() !== "");
    if (messages.length > 0) {
      return messages.join("; ");
    }
  }
  if (detail !== undefined && detail !== null) {
    try {
      return JSON.stringify(detail);
    } catch {
      return fallback;
    }
  }
  return fallback;
}

async function readErrorResponse(response: Response): Promise<ApiError> {
  const fallback =
    response.statusText.trim() !== ""
      ? `HTTP ${String(response.status)} ${response.statusText}`
      : `Request failed with status ${String(response.status)}`;
  try {
    const rawText = await response.text();
    if (rawText.trim() === "") {
      return new ApiError(response.status, fallback);
    }
    try {
      const parsed: unknown = JSON.parse(rawText);
      return new ApiError(response.status, parseErrorDetail(parsed, rawText));
    } catch {
      return new ApiError(response.status, rawText);
    }
  } catch {
    return new ApiError(response.status, fallback);
  }
}

async function fetchJson<T>(
  url: string,
  guard: (value: unknown) => value is T,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    throw await readErrorResponse(response);
  }
  const payload: unknown = await response.json();
  if (!guard(payload)) {
    throw new ApiError(response.status, "Unexpected response payload from server.");
  }
  return payload;
}

function signalInit(signal?: AbortSignal): RequestInit | undefined {
  return signal !== undefined ? { signal } : undefined;
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return fetchJson("/api/health", isHealthResponse, signalInit(signal));
}

export async function listCapabilities(signal?: AbortSignal): Promise<CapabilityDTO[]> {
  return fetchJson(
    "/api/capabilities",
    (value): value is CapabilityDTO[] => Array.isArray(value) && value.every(isCapabilityDTO),
    signalInit(signal),
  );
}

export async function getCapability(id: string, signal?: AbortSignal): Promise<CapabilityDTO> {
  return fetchJson(
    `/api/capabilities/${encodeURIComponent(id)}`,
    isCapabilityDTO,
    signalInit(signal),
  );
}

export async function uploadCapability(file: File): Promise<CapabilityDTO> {
  const formData = new FormData();
  formData.append("file", file);
  return fetchJson("/api/capabilities", isCapabilityDTO, {
    method: "POST",
    body: formData,
  });
}

export async function deleteCapability(id: string): Promise<void> {
  const response = await fetch(`/api/capabilities/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!response.ok) {
    throw await readErrorResponse(response);
  }
}

export function getCapabilityExportUrl(id: string): string {
  return `/api/capabilities/${encodeURIComponent(id)}/export`;
}

export async function listRuns(signal?: AbortSignal): Promise<RunListResponseDTO> {
  return fetchJson("/api/runs", isRunListResponseDTO, signalInit(signal));
}

export async function startRun(
  capabilityId: string,
  params: Record<string, unknown>,
  files: Record<string, File>,
): Promise<RunEntity> {
  const formData = new FormData();
  formData.append("params", JSON.stringify(params));
  for (const [fieldName, file] of Object.entries(files)) {
    formData.append(fieldName, file);
  }
  return fetchJson(
    `/api/capabilities/${encodeURIComponent(capabilityId)}/runs`,
    isRunEntity,
    {
      method: "POST",
      body: formData,
    },
  );
}

export async function getRun(jobId: string, signal?: AbortSignal): Promise<RunEntity> {
  return fetchJson(`/api/runs/${encodeURIComponent(jobId)}`, isRunEntity, signalInit(signal));
}

export async function killRun(jobId: string): Promise<void> {
  const response = await fetch(`/api/runs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
  });
  if (!response.ok) {
    throw await readErrorResponse(response);
  }
}

export async function sendRunStdin(
  jobId: string,
  input: string,
  eof = false,
): Promise<void> {
  const response = await fetch(`/api/runs/${encodeURIComponent(jobId)}/stdin`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ input, eof }),
  });
  if (!response.ok) {
    throw await readErrorResponse(response);
  }
}

export function getRunStreamUrl(jobId: string): string {
  return `/api/runs/${encodeURIComponent(jobId)}/stream`;
}

export function getRunLogUrl(jobId: string, download = false): string {
  return `/api/runs/${encodeURIComponent(jobId)}/log?download=${download ? "true" : "false"}`;
}

export async function listRunArtifacts(
  jobId: string,
  signal?: AbortSignal,
): Promise<ArtifactItemDTO[]> {
  return fetchJson(
    `/api/runs/${encodeURIComponent(jobId)}/artifacts`,
    (value): value is ArtifactItemDTO[] => Array.isArray(value) && value.every(isArtifactItemDTO),
    signalInit(signal),
  );
}

export function getArtifactUrl(jobId: string, artifactPath: string): string {
  const encodedPath = artifactPath
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return `/api/runs/${encodeURIComponent(jobId)}/artifacts/${encodedPath}`;
}
