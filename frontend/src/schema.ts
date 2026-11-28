import type { ParameterProperty, ParameterScalar } from "./models";

export interface ParsedParameterField {
  name: string;
  title: string;
  description: string | undefined;
  type: string;
  format: string | undefined;
  required: boolean;
  defaultValue: ParameterProperty["default"];
  enumValues: readonly ParameterScalar[] | undefined;
  minLength: number | undefined;
  maxLength: number | undefined;
  minimum: number | undefined;
  maximum: number | undefined;
  step: number | undefined;
  pattern: string | undefined;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isScalar(value: unknown): value is ParameterScalar {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

function asOptionalNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function asOptionalString(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

export function parseParameterSchema(rawSchema: Record<string, unknown>): ParsedParameterField[] {
  const rawProperties = rawSchema.properties;
  if (!isRecord(rawProperties)) {
    return [];
  }

  const requiredSet = new Set<string>();
  if (Array.isArray(rawSchema.required)) {
    for (const item of rawSchema.required) {
      if (typeof item === "string") {
        requiredSet.add(item);
      }
    }
  }

  const fields: ParsedParameterField[] = [];
  for (const [name, rawProp] of Object.entries(rawProperties)) {
    if (!isRecord(rawProp)) {
      continue;
    }

    const rawTitle = asOptionalString(rawProp.title);
    const enumList = Array.isArray(rawProp.enum) ? rawProp.enum.filter(isScalar) : undefined;
    const rawDefault = rawProp.default;
    const defaultValue: ParameterProperty["default"] =
      rawDefault === null ||
      isScalar(rawDefault) ||
      Array.isArray(rawDefault) ||
      isRecord(rawDefault)
        ? rawDefault
        : undefined;

    fields.push({
      name,
      title: rawTitle !== undefined && rawTitle.trim() !== "" ? rawTitle : name,
      description: asOptionalString(rawProp.description),
      type: asOptionalString(rawProp.type) ?? "string",
      format: asOptionalString(rawProp.format),
      required: requiredSet.has(name),
      defaultValue,
      enumValues: enumList !== undefined && enumList.length > 0 ? enumList : undefined,
      minLength: asOptionalNumber(rawProp.minLength),
      maxLength: asOptionalNumber(rawProp.maxLength),
      minimum: asOptionalNumber(rawProp.minimum),
      maximum: asOptionalNumber(rawProp.maximum),
      step: asOptionalNumber(rawProp.step),
      pattern: asOptionalString(rawProp.pattern),
    });
  }

  return fields;
}

export function formatUtcTimestamp(isoTimestamp: string | null | undefined): string {
  if (isoTimestamp === undefined || isoTimestamp === null || isoTimestamp.trim() === "") {
    return "—";
  }
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) {
    return isoTimestamp;
  }
  return date.toISOString().replace("T", " ").replace(/\.\d{3}Z$/, " UTC");
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${String(bytes)} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function getErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim() !== "") {
    return err.message;
  }
  return fallback;
}
