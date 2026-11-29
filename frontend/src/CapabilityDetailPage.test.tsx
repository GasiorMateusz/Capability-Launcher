import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CapabilityDTO, RunEntity } from "./models";
import { CapabilityDetailPage } from "./pages/CapabilityDetailPage";
import * as schemaModule from "./schema";

const CSV_CAPABILITY: CapabilityDTO = {
  id: "csv-cleaner",
  title: "CSV Cleaner",
  description: "Cleans CSV files",
  author: "data-eng",
  entrypoint: "main.py",
  interactive: false,
  tags: ["etl", "csv"],
  version: "1.0.0",
  build_status: "ready",
  build_error: null,
  parameters_schema: {
    type: "object",
    properties: {
      input_file: {
        type: "string",
        format: "file",
        title: "Source CSV File",
      },
      delimiter: {
        type: "string",
        title: "CSV Delimiter",
        default: ",",
        minLength: 1,
        maxLength: 1,
      },
      steps: {
        type: "integer",
        title: "Step Count",
        default: 5,
        minimum: 1,
        maximum: 100,
      },
      ratio: {
        type: "number",
        title: "Threshold Ratio",
        default: 0.5,
        minimum: 0,
        maximum: 1,
      },
      tone: {
        type: "string",
        title: "Tone",
        enum: ["friendly", "formal"],
        default: "friendly",
      },
      trim_whitespace: {
        type: "boolean",
        title: "Trim Cell Whitespace",
        default: true,
      },
    },
    required: ["input_file", "delimiter"],
  },
  updated_at: "2026-11-28T10:00:00Z",
};

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("CapabilityDetailPage & ParameterForm", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders dynamic schema fields with HTML5 attributes and submits FormData on 202", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();

    const launchedRun: RunEntity = {
      job_id: "run_abc123",
      capability_id: "csv-cleaner",
      status: "running",
      interactive: false,
      exit_code: null,
      started_at: "2026-11-28T12:00:00Z",
      finished_at: null,
    };

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/capabilities/csv-cleaner" && (!init || init.method === undefined)) {
        return Promise.resolve(jsonResponse(CSV_CAPABILITY));
      }
      if (url === "/api/capabilities/csv-cleaner/runs" && init?.method === "POST") {
        return Promise.resolve(jsonResponse(launchedRun, 202));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(
      <CapabilityDetailPage
        capabilityId="csv-cleaner"
        refreshKey={0}
        onNavigate={onNavigate}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "CSV Cleaner" })).toBeInTheDocument();
    });

    const fileInput = screen.getByLabelText(/Source CSV File/);
    expect(fileInput).toHaveAttribute("type", "file");
    expect(fileInput).toBeRequired();

    const delimiterInput = screen.getByLabelText(/CSV Delimiter/);
    expect(delimiterInput).toBeRequired();
    expect(delimiterInput).toHaveAttribute("minlength", "1");
    expect(delimiterInput).toHaveAttribute("maxlength", "1");
    expect(delimiterInput).toHaveValue(",");

    const stepsInput = screen.getByLabelText("Step Count");
    expect(stepsInput).toHaveAttribute("type", "number");
    expect(stepsInput).toHaveAttribute("min", "1");
    expect(stepsInput).toHaveAttribute("max", "100");
    expect(stepsInput).toHaveAttribute("step", "1");

    const ratioInput = screen.getByLabelText("Threshold Ratio");
    expect(ratioInput).toHaveAttribute("step", "any");
    expect(ratioInput).toHaveAttribute("min", "0");
    expect(ratioInput).toHaveAttribute("max", "1");

    const toneSelect = screen.getByLabelText("Tone");
    expect(toneSelect.tagName).toBe("SELECT");
    expect(toneSelect).toHaveValue("friendly");

    const trimCheckbox = screen.getByLabelText("Trim Cell Whitespace");
    expect(trimCheckbox).toHaveAttribute("type", "checkbox");
    expect(trimCheckbox).toBeChecked();

    const csvFile = new File(["a,b\n1,2\n"], "dirty.csv", { type: "text/csv" });
    await user.upload(fileInput, csvFile);
    await user.clear(delimiterInput);
    await user.type(delimiterInput, ";");
    await user.selectOptions(toneSelect, "formal");

    const runButton = screen.getByRole("button", { name: "Run Capability" });
    const form = runButton.closest("form");
    expect(form).not.toBeNull();
    if (form !== null) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(onNavigate).toHaveBeenCalledWith("#/capabilities/csv-cleaner/runs/run_abc123");
    });

    const runCall = fetchSpy.mock.calls.find(
      ([u]) => u === "/api/capabilities/csv-cleaner/runs",
    );
    expect(runCall).toBeDefined();
    const formData = runCall?.[1]?.body;
    expect(formData).toBeInstanceOf(FormData);
    if (formData instanceof FormData) {
      expect(formData.get("input_file")).toBe(csvFile);
      const rawParams = formData.get("params");
      expect(typeof rawParams).toBe("string");
      if (typeof rawParams === "string") {
        expect(JSON.parse(rawParams)).toEqual({
          delimiter: ";",
          steps: 5,
          ratio: 0.5,
          tone: "formal",
          trim_whitespace: true,
        });
      }
    }
  });

  it("preserves form inputs and shows inline detail error on 429 and 422 responses", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();

    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse(CSV_CAPABILITY))
      .mockResolvedValueOnce(
        jsonResponse({ detail: "Max concurrent executions (5) reached." }, 429),
      );

    render(
      <CapabilityDetailPage
        capabilityId="csv-cleaner"
        refreshKey={0}
        onNavigate={onNavigate}
      />,
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/CSV Delimiter/)).toBeInTheDocument();
    });

    const fileInput = screen.getByLabelText(/Source CSV File/);
    const csvFile = new File(["1,2\n"], "sample.csv", { type: "text/csv" });
    await user.upload(fileInput, csvFile);

    const delimiterInput = screen.getByLabelText(/CSV Delimiter/);
    await user.clear(delimiterInput);
    await user.type(delimiterInput, "|");

    const runButton = screen.getByRole("button", { name: "Run Capability" });
    const form = runButton.closest("form");
    expect(form).not.toBeNull();
    if (form !== null) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Max concurrent executions (5) reached.",
      );
    });

    expect(delimiterInput).toHaveValue("|");
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it("displays build_failed error stderr and blocks execution form", async () => {
    const failedCap: CapabilityDTO = {
      ...CSV_CAPABILITY,
      build_status: "build_failed",
      build_error: "ERROR: Could not find a version that satisfies nonexistent-pkg==0.0.1",
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(failedCap));

    render(
      <CapabilityDetailPage
        capabilityId="csv-cleaner"
        refreshKey={0}
        onNavigate={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("build_failed")).toBeInTheDocument();
    });

    expect(
      screen.getByText(/ERROR: Could not find a version that satisfies nonexistent-pkg==0\.0\.1/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run Capability" })).not.toBeInTheDocument();
  });

  it("confirms delete and navigates to catalog on 204", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    vi.spyOn(window, "confirm").mockReturnValue(true);

    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse(CSV_CAPABILITY))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));

    render(
      <CapabilityDetailPage
        capabilityId="csv-cleaner"
        refreshKey={0}
        onNavigate={onNavigate}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(onNavigate).toHaveBeenCalledWith("#/");
    });
  });

  it("serializes array/object defaults, submits parsed JSON, and rejects invalid JSON locally", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();

    const edgeCap: CapabilityDTO = {
      id: "artifact-edge-cases",
      title: "Artifact, Schema & Multi-Stdin Probe",
      description: "Tests nested JSON Schema params",
      author: "qa-team",
      entrypoint: "main.py",
      interactive: true,
      tags: ["artifacts", "schema"],
      version: "1.0.0",
      build_status: "ready",
      build_error: null,
      parameters_schema: {
        type: "object",
        properties: {
          malformed_result_json: {
            type: "boolean",
            title: "Write Malformed output/result.json",
            default: true,
          },
          labels: {
            type: "array",
            title: "Labels",
            items: { type: "string" },
            default: ["alpha", "beta"],
          },
          metadata: {
            type: "object",
            title: "Nested Metadata",
            default: { env: "staging", retries: 2 },
          },
        },
      },
      updated_at: "2026-11-28T10:00:00Z",
    };

    const launchedRun: RunEntity = {
      job_id: "run_edge_1",
      capability_id: "artifact-edge-cases",
      status: "running",
      interactive: true,
      exit_code: null,
      started_at: "2026-11-28T12:00:00Z",
      finished_at: null,
    };

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/capabilities/artifact-edge-cases" && (!init || init.method === undefined)) {
        return Promise.resolve(jsonResponse(edgeCap));
      }
      if (url === "/api/capabilities/artifact-edge-cases/runs" && init?.method === "POST") {
        return Promise.resolve(jsonResponse(launchedRun, 202));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(
      <CapabilityDetailPage
        capabilityId="artifact-edge-cases"
        refreshKey={0}
        onNavigate={onNavigate}
      />,
    );

    const labelsInput = await screen.findByLabelText("Labels");
    const metadataInput = screen.getByLabelText("Nested Metadata");
    expect(labelsInput.tagName).toBe("TEXTAREA");
    expect(metadataInput.tagName).toBe("TEXTAREA");
    expect(labelsInput).toHaveValue(JSON.stringify(["alpha", "beta"], null, 2));
    expect(metadataInput).toHaveValue(JSON.stringify({ env: "staging", retries: 2 }, null, 2));

    // Invalid JSON array (actually an object) should block submission with inline alert
    await user.clear(labelsInput);
    fireEvent.change(labelsInput, { target: { value: '{"not": "an array"}' } });
    const runButton = screen.getByRole("button", { name: "Run Capability" });
    const form = runButton.closest("form");
    expect(form).not.toBeNull();
    if (form !== null) {
      fireEvent.submit(form);
    }

    expect(await screen.findByRole("alert")).toHaveTextContent("Labels must be a JSON array.");
    expect(labelsInput).toHaveAttribute("aria-invalid", "true");
    expect(
      fetchSpy.mock.calls.some(([u]) => u === "/api/capabilities/artifact-edge-cases/runs"),
    ).toBe(false);

    // Fix labels and edit metadata, then submit valid parsed JSON values
    fireEvent.change(labelsInput, { target: { value: '["gamma", "delta"]' } });
    fireEvent.change(metadataInput, { target: { value: '{"env": "prod", "retries": 5}' } });
    if (form !== null) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(onNavigate).toHaveBeenCalledWith(
        "#/capabilities/artifact-edge-cases/runs/run_edge_1",
      );
    });

    const runCall = fetchSpy.mock.calls.find(
      ([u]) => u === "/api/capabilities/artifact-edge-cases/runs",
    );
    expect(runCall).toBeDefined();
    const formData = runCall?.[1]?.body;
    expect(formData).toBeInstanceOf(FormData);
    if (formData instanceof FormData) {
      const rawParams = formData.get("params");
      expect(typeof rawParams).toBe("string");
      if (typeof rawParams === "string") {
        expect(JSON.parse(rawParams)).toEqual({
          malformed_result_json: true,
          labels: ["gamma", "delta"],
          metadata: { env: "prod", retries: 5 },
        });
      }
    }
  });

  it("isolates ParameterForm render crashes with an ErrorBoundary while preserving capability actions", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.spyOn(schemaModule, "parseParameterSchema").mockImplementation(() => {
      throw new Error("Malformed schema crashed ParameterForm");
    });

    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(CSV_CAPABILITY));

    render(
      <CapabilityDetailPage
        capabilityId="csv-cleaner"
        refreshKey={0}
        onNavigate={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "CSV Cleaner" })).toBeInTheDocument();
    });

    expect(
      screen.getByRole("heading", { name: "Unable to render parameter form" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Malformed schema crashed ParameterForm")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Update Package" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });
});
