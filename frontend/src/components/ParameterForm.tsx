import { useEffect, useId, useMemo, useState } from "react";
import type { ParameterScalar } from "../models";
import { type ParsedParameterField, parseParameterSchema } from "../schema";

export interface ParameterFormProps {
  schema: Record<string, unknown>;
  submitting: boolean;
  error: string | null;
  onSubmit: (params: Record<string, unknown>, files: Record<string, File>) => Promise<void>;
}

interface FormState {
  strings: Record<string, string>;
  booleans: Record<string, boolean>;
  files: Record<string, File | null>;
}

function buildInitialState(fields: readonly ParsedParameterField[]): FormState {
  const strings: Record<string, string> = {};
  const booleans: Record<string, boolean> = {};
  const files: Record<string, File | null> = {};

  for (const field of fields) {
    if (field.format === "file") {
      files[field.name] = null;
      continue;
    }

    if (field.type === "boolean" && field.enumValues === undefined) {
      booleans[field.name] = typeof field.defaultValue === "boolean" ? field.defaultValue : false;
      continue;
    }

    if (field.type === "array") {
      strings[field.name] = Array.isArray(field.defaultValue)
        ? JSON.stringify(field.defaultValue, null, 2)
        : "";
      continue;
    }

    if (field.type === "object") {
      strings[field.name] =
        typeof field.defaultValue === "object" &&
        field.defaultValue !== null &&
        !Array.isArray(field.defaultValue)
          ? JSON.stringify(field.defaultValue, null, 2)
          : "";
      continue;
    }

    if (
      typeof field.defaultValue === "string" ||
      typeof field.defaultValue === "number" ||
      typeof field.defaultValue === "boolean"
    ) {
      strings[field.name] = String(field.defaultValue);
    } else if (field.enumValues !== undefined && field.enumValues.length > 0 && !field.required) {
      strings[field.name] = "";
    } else {
      strings[field.name] = "";
    }
  }

  return { strings, booleans, files };
}

function parseEnumSelection(
  rawValue: string,
  enumValues: readonly ParameterScalar[],
): ParameterScalar {
  for (const candidate of enumValues) {
    if (String(candidate) === rawValue) {
      return candidate;
    }
  }
  return rawValue;
}

export function ParameterForm({ schema, submitting, error, onSubmit }: ParameterFormProps) {
  const formPrefix = useId();
  const fields = useMemo(() => parseParameterSchema(schema), [schema]);

  const [formState, setFormState] = useState<FormState>(() => buildInitialState(fields));
  const [validationError, setValidationError] = useState<string | null>(null);
  const [invalidFields, setInvalidFields] = useState<ReadonlySet<string>>(() => new Set());

  useEffect(() => {
    setFormState(buildInitialState(fields));
    setValidationError(null);
    setInvalidFields(new Set());
  }, [fields]);

  function setStringField(fieldName: string, nextValue: string): void {
    setFormState((prev) => ({
      ...prev,
      strings: { ...prev.strings, [fieldName]: nextValue },
    }));
    if (invalidFields.has(fieldName)) {
      setInvalidFields((prev) => {
        const next = new Set(prev);
        next.delete(fieldName);
        return next;
      });
      setValidationError(null);
    }
  }

  async function handleFormSubmit(): Promise<void> {
    const params: Record<string, unknown> = {};
    const filesToUpload: Record<string, File> = {};
    const errors: string[] = [];
    const nextInvalid = new Set<string>();

    for (const field of fields) {
      if (field.format === "file") {
        const file = formState.files[field.name] ?? null;
        if (file !== null) {
          filesToUpload[field.name] = file;
        }
        continue;
      }

      if (field.type === "boolean" && field.enumValues === undefined) {
        params[field.name] = formState.booleans[field.name] ?? false;
        continue;
      }

      const rawValue = formState.strings[field.name] ?? "";

      if (field.enumValues !== undefined) {
        if (rawValue !== "") {
          params[field.name] = parseEnumSelection(rawValue, field.enumValues);
        }
        continue;
      }

      if (field.type === "integer" || field.type === "number") {
        if (rawValue.trim() !== "") {
          const parsedNumber = Number(rawValue);
          params[field.name] = Number.isNaN(parsedNumber) ? rawValue : parsedNumber;
        }
        continue;
      }

      if (field.type === "array" || field.type === "object") {
        const trimmed = rawValue.trim();
        if (trimmed === "") {
          if (field.required) {
            nextInvalid.add(field.name);
            errors.push(`${field.title} is required.`);
          }
          continue;
        }

        let parsed: unknown;
        try {
          parsed = JSON.parse(trimmed);
        } catch {
          nextInvalid.add(field.name);
          errors.push(
            `${field.title} must be a valid JSON ${field.type === "array" ? "array" : "object"}.`,
          );
          continue;
        }

        if (field.type === "array" && !Array.isArray(parsed)) {
          nextInvalid.add(field.name);
          errors.push(`${field.title} must be a JSON array.`);
          continue;
        }

        if (
          field.type === "object" &&
          (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))
        ) {
          nextInvalid.add(field.name);
          errors.push(`${field.title} must be a JSON object.`);
          continue;
        }

        params[field.name] = parsed;
        continue;
      }

      if (rawValue !== "" || field.required || field.defaultValue === "") {
        params[field.name] = rawValue;
      }
    }

    if (errors.length > 0) {
      setInvalidFields(nextInvalid);
      setValidationError(errors.join(" "));
      return;
    }

    setInvalidFields(new Set());
    setValidationError(null);
    await onSubmit(params, filesToUpload);
  }

  return (
    <form
      className="parameter-form"
      onSubmit={(event) => {
        event.preventDefault();
        void handleFormSubmit();
      }}
    >
      {fields.length === 0 ? (
        <p className="muted-note">No input parameters required for this capability.</p>
      ) : (
        <div className="form-fields">
          {fields.map((field) => {
            const inputId = `${formPrefix}-${field.name}`;

            if (field.format === "file") {
              return (
                <div key={field.name} className="form-field">
                  <label htmlFor={inputId}>
                    {field.title}
                    {field.required && <span className="required-mark"> *</span>}
                  </label>
                  <input
                    id={inputId}
                    name={field.name}
                    type="file"
                    required={field.required}
                    disabled={submitting}
                    onChange={(event) => {
                      const file = event.target.files?.[0] ?? null;
                      setFormState((prev) => ({
                        ...prev,
                        files: { ...prev.files, [field.name]: file },
                      }));
                    }}
                  />
                  {field.description !== undefined && (
                    <p className="field-help">{field.description}</p>
                  )}
                </div>
              );
            }

            if (field.enumValues !== undefined) {
              const currentValue = formState.strings[field.name] ?? "";
              return (
                <div key={field.name} className="form-field">
                  <label htmlFor={inputId}>
                    {field.title}
                    {field.required && <span className="required-mark"> *</span>}
                  </label>
                  <select
                    id={inputId}
                    name={field.name}
                    required={field.required}
                    disabled={submitting}
                    value={currentValue}
                    onChange={(event) => {
                      const nextValue = event.target.value;
                      setFormState((prev) => ({
                        ...prev,
                        strings: { ...prev.strings, [field.name]: nextValue },
                      }));
                    }}
                  >
                    {currentValue === "" && <option value="">-- Select --</option>}
                    {field.enumValues.map((opt) => {
                      const optionValue = String(opt);
                      return (
                        <option key={optionValue} value={optionValue}>
                          {optionValue}
                        </option>
                      );
                    })}
                  </select>
                  {field.description !== undefined && (
                    <p className="field-help">{field.description}</p>
                  )}
                </div>
              );
            }

            if (field.type === "boolean") {
              const checked = formState.booleans[field.name] ?? false;
              return (
                <div key={field.name} className="form-field form-field-checkbox">
                  <label htmlFor={inputId} className="checkbox-label">
                    <input
                      id={inputId}
                      name={field.name}
                      type="checkbox"
                      checked={checked}
                      disabled={submitting}
                      onChange={(event) => {
                        const isChecked = event.target.checked;
                        setFormState((prev) => ({
                          ...prev,
                          booleans: { ...prev.booleans, [field.name]: isChecked },
                        }));
                      }}
                    />
                    <span>{field.title}</span>
                  </label>
                  {field.description !== undefined && (
                    <p className="field-help">{field.description}</p>
                  )}
                </div>
              );
            }

            if (field.type === "integer" || field.type === "number") {
              const currentValue = formState.strings[field.name] ?? "";
              const stepAttr = field.type === "integer" ? 1 : (field.step ?? "any");
              return (
                <div key={field.name} className="form-field">
                  <label htmlFor={inputId}>
                    {field.title}
                    {field.required && <span className="required-mark"> *</span>}
                  </label>
                  <input
                    id={inputId}
                    name={field.name}
                    type="number"
                    required={field.required}
                    disabled={submitting}
                    step={stepAttr}
                    {...(field.minimum !== undefined ? { min: field.minimum } : {})}
                    {...(field.maximum !== undefined ? { max: field.maximum } : {})}
                    value={currentValue}
                    onChange={(event) => {
                      const nextValue = event.target.value;
                      setFormState((prev) => ({
                        ...prev,
                        strings: { ...prev.strings, [field.name]: nextValue },
                      }));
                    }}
                  />
                  {field.description !== undefined && (
                    <p className="field-help">{field.description}</p>
                  )}
                </div>
              );
            }

            if (field.type === "array" || field.type === "object") {
              const currentValue = formState.strings[field.name] ?? "";
              return (
                <div key={field.name} className="form-field">
                  <label htmlFor={inputId}>
                    {field.title}
                    {field.required && <span className="required-mark"> *</span>}
                  </label>
                  <textarea
                    id={inputId}
                    name={field.name}
                    rows={4}
                    required={field.required}
                    disabled={submitting}
                    placeholder={field.type === "array" ? '["item1", "item2"]' : '{"key": "value"}'}
                    aria-invalid={invalidFields.has(field.name) ? true : undefined}
                    value={currentValue}
                    onChange={(event) => {
                      setStringField(field.name, event.target.value);
                    }}
                  />
                  {field.description !== undefined && (
                    <p className="field-help">{field.description}</p>
                  )}
                </div>
              );
            }

            const currentValue = formState.strings[field.name] ?? "";
            return (
              <div key={field.name} className="form-field">
                <label htmlFor={inputId}>
                  {field.title}
                  {field.required && <span className="required-mark"> *</span>}
                </label>
                <input
                  id={inputId}
                  name={field.name}
                  type="text"
                  required={field.required}
                  disabled={submitting}
                  {...(field.minLength !== undefined ? { minLength: field.minLength } : {})}
                  {...(field.maxLength !== undefined ? { maxLength: field.maxLength } : {})}
                  {...(field.pattern !== undefined ? { pattern: field.pattern } : {})}
                  value={currentValue}
                  onChange={(event) => {
                    setStringField(field.name, event.target.value);
                  }}
                />
                {field.description !== undefined && (
                  <p className="field-help">{field.description}</p>
                )}
              </div>
            );
          })}
        </div>
      )}

      {(validationError ?? error) !== null && (
        <div className="error-banner" role="alert">
          {validationError ?? error}
        </div>
      )}

      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={submitting}>
          {submitting ? "Launching..." : "Run Capability"}
        </button>
      </div>
    </form>
  );
}
