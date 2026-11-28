import type { components } from "./types";

export type HealthResponse = components["schemas"]["HealthResponse"];

export type BuildStatus = "building" | "ready" | "build_failed";

export type RunStatus = "running" | "completed" | "failed" | "killed" | "timed_out";

export type TerminalRunStatus = "completed" | "failed" | "killed" | "timed_out";

export type ParameterScalar = string | number | boolean;

export type ParameterDefault =
  | ParameterScalar
  | null
  | readonly unknown[]
  | Record<string, unknown>;

export interface ParameterProperty {
  type?: string;
  title?: string;
  description?: string;
  format?: string;
  default?: ParameterDefault;
  enum?: readonly ParameterScalar[];
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
  step?: number;
  pattern?: string;
}

export interface ParameterSchema {
  type?: string;
  properties?: Record<string, ParameterProperty>;
  required?: readonly string[];
}

export interface CapabilityDTO {
  id: string;
  title: string;
  description: string;
  author: string;
  entrypoint: string;
  tags: string[];
  version: string;
  build_status: BuildStatus;
  build_error?: string | null;
  parameters_schema: Record<string, unknown>;
  updated_at: string;
}

export interface RunEntity {
  job_id: string;
  capability_id: string;
  status: RunStatus;
  exit_code?: number | null;
  started_at: string;
  finished_at?: string | null;
}

export interface RunListResponseDTO {
  items: RunEntity[];
  active_count: number;
  max_concurrent: number;
}

export interface ArtifactItemDTO {
  path: string;
  size_bytes: number;
}

export interface RunExitEventDTO {
  status: TerminalRunStatus;
  exit_code?: number | null;
  finished_at: string;
}

export interface ValidationErrorItem {
  loc?: readonly (string | number)[];
  msg: string;
  type?: string;
}

export interface ApiErrorPayload {
  detail?: string | readonly ValidationErrorItem[] | Record<string, unknown> | null;
}
