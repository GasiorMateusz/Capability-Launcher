import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { UploadDialog } from "./components/UploadDialog";
import type { CapabilityDTO } from "./models";

const SAMPLE_CAPABILITY: CapabilityDTO = {
  id: "csv-cleaner",
  title: "CSV Cleaner",
  description: "Cleans CSV files",
  author: "data-eng",
  entrypoint: "main.py",
  interactive: false,
  tags: ["etl"],
  version: "1.0.0",
  build_status: "ready",
  build_error: null,
  parameters_schema: {},
  updated_at: "2026-11-28T10:00:00Z",
};

describe("UploadDialog", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("uploads a .zip file via FormData, invokes onUploaded, and closes on 201", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onUploaded = vi.fn();

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(SAMPLE_CAPABILITY), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <UploadDialog open={true} mode="upload" onClose={onClose} onUploaded={onUploaded} />,
    );

    const fileInput = screen.getByLabelText("Capability Package (.zip)");
    const zipFile = new File(["zip-bytes"], "csv-cleaner.zip", { type: "application/zip" });
    await user.upload(fileInput, zipFile);

    const submitButton = screen.getByRole("button", { name: "Upload Capability" });
    const form = submitButton.closest("form");
    expect(form).not.toBeNull();
    if (form !== null) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(onUploaded).toHaveBeenCalledWith(SAMPLE_CAPABILITY);
    });
    expect(onClose).toHaveBeenCalledTimes(1);

    const [url, init] = fetchSpy.mock.calls[0] ?? [];
    expect(url).toBe("/api/capabilities");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeInstanceOf(FormData);
    const body = init?.body as FormData;
    expect(body.get("file")).toBe(zipFile);
  });

  it("keeps dialog open and shows inline detail error on 400 and 422 responses", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onUploaded = vi.fn();

    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Path traversal detected in archive." }), {
          status: 400,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [{ loc: ["manifest", "id"], msg: "String should match pattern" }],
          }),
          {
            status: 422,
            headers: { "Content-Type": "application/json" },
          },
        ),
      );

    render(
      <UploadDialog open={true} mode="update" onClose={onClose} onUploaded={onUploaded} />,
    );

    const fileInput = screen.getByLabelText("Capability Package (.zip)");
    const badFile = new File(["bad"], "bad.zip", { type: "application/zip" });
    await user.upload(fileInput, badFile);

    const submitButton = screen.getByRole("button", { name: "Update Package" });
    const form = submitButton.closest("form");
    expect(form).not.toBeNull();
    if (form !== null) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Path traversal detected in archive.",
      );
    });
    expect(onClose).not.toHaveBeenCalled();
    expect(onUploaded).not.toHaveBeenCalled();

    if (form !== null) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "manifest.id: String should match pattern",
      );
    });
    expect(onClose).not.toHaveBeenCalled();
  });
});
