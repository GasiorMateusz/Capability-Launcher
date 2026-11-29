import type { components } from "./types";

export type HealthResponse = components["schemas"]["HealthResponse"];

export type CapabilityDTO = components["schemas"]["CapabilityDTO"];

export type BuildStatus = CapabilityDTO["build_status"];

export type RunEntity = components["schemas"]["RunEntity"];

export type RunStatus = RunEntity["status"];

export type TerminalRunStatus = Exclude<RunStatus, "queued" | "running">;

export type RunListResponseDTO = components["schemas"]["RunListResponseDTO"];

export type RunStdinRequest = components["schemas"]["RunStdinRequest"];

export type ArtifactItemDTO = components["schemas"]["ArtifactItemDTO"];

export interface RunExitEventDTO {
  status: TerminalRunStatus;
  exit_code?: RunEntity["exit_code"];
  finished_at: string;
}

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

export type OpenAPIValidationError = components["schemas"]["ValidationError"];

export interface ValidationErrorItem {
  loc?: readonly (string | number)[];
  msg: OpenAPIValidationError["msg"];
  type?: OpenAPIValidationError["type"];
}

export interface ApiErrorPayload {
  detail?: string | readonly ValidationErrorItem[] | Record<string, unknown> | null;
}
