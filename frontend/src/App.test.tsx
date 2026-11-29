import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { CapabilityDTO } from "./models";
import * as schemaModule from "./schema";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("App", () => {
  beforeEach(() => {
    window.location.hash = "#/";
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.location.hash = "";
  });

  it("renders Capability Launcher heading and ok health status", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/health") {
        return Promise.resolve(jsonResponse({ status: "ok" }));
      }
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/api/runs") {
        return Promise.resolve(
          jsonResponse({
            items: [],
            active_count: 0,
            max_concurrent: 5,
            queued_count: 0,
            max_queued: 50,
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<App />);

    expect(screen.getByRole("heading", { name: "Capability Launcher" })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("ok")).toBeInTheDocument();
    });

    expect(fetchSpy).toHaveBeenCalledWith("/api/health", {
      signal: expect.any(AbortSignal) as AbortSignal,
    });
  });

  it("displays unavailable when health endpoint returns 503", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/health") {
        return Promise.resolve(jsonResponse({ detail: "DATA_DIR unavailable" }, 503));
      }
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/api/runs") {
        return Promise.resolve(
          jsonResponse({
            items: [],
            active_count: 0,
            max_concurrent: 5,
            queued_count: 0,
            max_queued: 50,
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("unavailable")).toBeInTheDocument();
    });
  });

  it("renders Page Not Found with link back to catalog on unknown hash routes", async () => {
    window.location.hash = "#/unknown/path";
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({ status: "ok" }));

    render(<App />);

    expect(screen.getByRole("heading", { name: "Page Not Found" })).toBeInTheDocument();
    const backLink = screen.getByRole("link", { name: "Back to Catalog" });
    expect(backLink).toHaveAttribute("href", "#/");

    await waitFor(() => {
      expect(screen.getByText("ok")).toBeInTheDocument();
    });
  });

  it("opens the Upload Capability modal from the top navigation bar", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/health") {
        return Promise.resolve(jsonResponse({ status: "ok" }));
      }
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/api/runs") {
        return Promise.resolve(
          jsonResponse({
            items: [],
            active_count: 0,
            max_concurrent: 5,
            queued_count: 0,
            max_queued: 50,
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<App />);

    await user.click(screen.getByRole("button", { name: "Upload Capability" }));
    expect(screen.getByRole("heading", { name: "Upload Capability" })).toBeInTheDocument();
    expect(screen.getByLabelText("Capability Package (.zip)")).toBeInTheDocument();
  });

  it("isolates runtime render errors in capability views with ErrorBoundary and recovers on navigation", async () => {
    const user = userEvent.setup();
    window.location.hash = "#/capabilities/csv-cleaner";
    vi.spyOn(console, "error").mockImplementation(() => {});
    const timestampSpy = vi
      .spyOn(schemaModule, "formatUtcTimestamp")
      .mockImplementation(() => {
        throw new Error("Unexpected capability render error");
      });

    const capability: CapabilityDTO = {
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
      parameters_schema: { type: "object", properties: {} },
      updated_at: "2026-11-28T10:00:00Z",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/health") {
        return Promise.resolve(jsonResponse({ status: "ok" }));
      }
      if (url === "/api/capabilities/csv-cleaner") {
        return Promise.resolve(jsonResponse(capability));
      }
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse([capability]));
      }
      if (url === "/api/runs") {
        return Promise.resolve(
          jsonResponse({
            items: [],
            active_count: 0,
            max_concurrent: 5,
            queued_count: 0,
            max_queued: 50,
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Unable to render capability view" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Unexpected capability render error")).toBeInTheDocument();

    // Top navigation remains mounted and functional
    expect(screen.getByRole("link", { name: "Capability Launcher" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload Capability" })).toBeInTheDocument();

    timestampSpy.mockRestore();
    await user.click(screen.getByRole("link", { name: "Back to Catalog" }));
    expect(await screen.findByRole("heading", { name: "Capability Launcher" })).toBeInTheDocument();
  });
});
