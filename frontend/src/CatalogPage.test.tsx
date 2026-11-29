import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CapabilityDTO, RunListResponseDTO } from "./models";
import { CatalogPage } from "./pages/CatalogPage";

const CAPS_READY: CapabilityDTO[] = [
  {
    id: "older-tool",
    title: "Older Tool",
    description: "Legacy helper script",
    author: "ops",
    entrypoint: "main.py",
    interactive: false,
    tags: ["ops", "legacy"],
    version: "1.0.0",
    build_status: "ready",
    build_error: null,
    parameters_schema: {},
    updated_at: "2026-11-28T08:00:00Z",
  },
  {
    id: "csv-cleaner",
    title: "CSV Cleaner",
    description: "Normalizes CSV delimiters and trims cells",
    author: "data-eng",
    entrypoint: "main.py",
    interactive: false,
    tags: ["etl", "csv"],
    version: "2.1.0",
    build_status: "ready",
    build_error: null,
    parameters_schema: {},
    updated_at: "2026-11-28T11:00:00Z",
  },
];

const SAMPLE_RUNS: RunListResponseDTO = {
  items: [
    {
      job_id: "run_active_1",
      capability_id: "csv-cleaner",
      status: "running",
      interactive: false,
      exit_code: null,
      queued_at: null,
      started_at: "2026-11-28T11:05:00Z",
      finished_at: null,
    },
    {
      job_id: "run_queued_3",
      capability_id: "csv-cleaner",
      status: "queued",
      interactive: false,
      exit_code: null,
      queued_at: "2026-11-28T11:05:01Z",
      started_at: null,
      finished_at: null,
    },
    {
      job_id: "run_done_2",
      capability_id: "older-tool",
      status: "completed",
      interactive: false,
      exit_code: 0,
      queued_at: null,
      started_at: "2026-11-28T10:00:00Z",
      finished_at: "2026-11-28T10:00:05Z",
    },
  ],
  active_count: 1,
  max_concurrent: 5,
  queued_count: 1,
  max_queued: 50,
};

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("CatalogPage", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("sorts capabilities by updated_at desc and filters by keyword and tag", async () => {
    const user = userEvent.setup();

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse(CAPS_READY));
      }
      if (url === "/api/runs") {
        return Promise.resolve(jsonResponse(SAMPLE_RUNS));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<CatalogPage refreshKey={0} />);

    await waitFor(() => {
      expect(screen.getByRole("link", { name: "CSV Cleaner" })).toBeInTheDocument();
    });

    const headings = screen.getAllByRole("heading", { level: 2 });
    expect(headings.map((h) => h.textContent)).toEqual(["CSV Cleaner", "Older Tool"]);

    // Keyword filter
    const searchInput = screen.getByLabelText("Search capabilities");
    await user.type(searchInput, "legacy");
    expect(screen.queryByRole("link", { name: "CSV Cleaner" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Older Tool" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getByRole("link", { name: "CSV Cleaner" })).toBeInTheDocument();

    // Tag filter
    const tagSelect = screen.getByLabelText("Filter by tag");
    await user.selectOptions(tagSelect, "etl");
    expect(screen.getByRole("link", { name: "CSV Cleaner" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Older Tool" })).not.toBeInTheDocument();
  });

  it("renders native details Runs panel and kills an active run after confirm", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    let runsCallCount = 0;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse(CAPS_READY));
      }
      if (url === "/api/runs") {
        runsCallCount += 1;
        if (runsCallCount === 1) {
          return Promise.resolve(jsonResponse(SAMPLE_RUNS));
        }
        return Promise.resolve(
          jsonResponse({
            items: [
              {
                job_id: "run_active_1",
                capability_id: "csv-cleaner",
                status: "killed",
                interactive: false,
                exit_code: null,
                queued_at: null,
                started_at: "2026-11-28T11:05:00Z",
                finished_at: "2026-11-28T11:06:00Z",
              },
              {
                job_id: "run_queued_3",
                capability_id: "csv-cleaner",
                status: "queued",
                interactive: false,
                exit_code: null,
                queued_at: "2026-11-28T11:05:01Z",
                started_at: null,
                finished_at: null,
              },
            ],
            active_count: 0,
            max_concurrent: 5,
            queued_count: 1,
            max_queued: 50,
          }),
        );
      }
      if (url === "/api/runs/run_active_1" && init?.method === "DELETE") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<CatalogPage refreshKey={0} />);

    await waitFor(() => {
      expect(screen.getByText("1 / 5 active")).toBeInTheDocument();
      expect(screen.getByText("1 / 50 queued")).toBeInTheDocument();
    });

    const summary = screen.getByText("Runs").closest("summary");
    expect(summary).not.toBeNull();
    if (summary !== null) {
      await user.click(summary);
    }

    const activeLink = screen.getByRole("link", { name: "run_active_1" });
    expect(activeLink).toHaveAttribute("href", "#/capabilities/csv-cleaner/runs/run_active_1");
    const queuedLink = screen.getByRole("link", { name: "run_queued_3" });
    expect(queuedLink).toHaveAttribute("href", "#/capabilities/csv-cleaner/runs/run_queued_3");
    const queuedRow = queuedLink.closest("li");
    expect(queuedRow).not.toBeNull();
    if (queuedRow !== null) {
      expect(within(queuedRow).getByText("queued")).toBeInTheDocument();
      expect(within(queuedRow).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: "run_done_2" })).toHaveAttribute(
      "href",
      "#/capabilities/older-tool/runs/run_done_2",
    );

    const activeRow = activeLink.closest("li");
    expect(activeRow).not.toBeNull();
    if (activeRow !== null) {
      await user.click(within(activeRow).getByRole("button", { name: "Kill" }));
    }

    expect(confirmSpy).toHaveBeenCalledWith("Kill running job run_active_1?");
    await waitFor(() => {
      expect(screen.getByText("0 / 5 active")).toBeInTheDocument();
    });

    expect(fetchSpy).toHaveBeenCalledWith("/api/runs/run_active_1", { method: "DELETE" });
  });

  it("polls GET /api/capabilities only while a capability is building", async () => {
    vi.useFakeTimers();

    const baseCap: CapabilityDTO = {
      id: "csv-cleaner",
      title: "CSV Cleaner",
      description: "Normalizes CSV delimiters and trims cells",
      author: "data-eng",
      entrypoint: "main.py",
      interactive: false,
      tags: ["etl", "csv"],
      version: "2.1.0",
      build_status: "ready",
      build_error: null,
      parameters_schema: {},
      updated_at: "2026-11-28T11:00:00Z",
    };

    const buildingCap: CapabilityDTO = {
      ...baseCap,
      build_status: "building",
    };
    const readyCap: CapabilityDTO = {
      ...baseCap,
      build_status: "ready",
    };

    let capsCalls = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/capabilities") {
        capsCalls += 1;
        return Promise.resolve(jsonResponse([capsCalls === 1 ? buildingCap : readyCap]));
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

    render(<CatalogPage refreshKey={0} />);

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("building")).toBeInTheDocument();
    expect(capsCalls).toBe(1);

    // Advance 2.5s -> triggers 2nd poll which returns "ready"
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(capsCalls).toBe(2);

    // Advance another 5s -> no further polling once ready
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(capsCalls).toBe(2);
  });

  it("cancels a queued run from the Runs panel after confirm", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    let runsCallCount = 0;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/capabilities") {
        return Promise.resolve(jsonResponse(CAPS_READY));
      }
      if (url === "/api/runs") {
        runsCallCount += 1;
        if (runsCallCount === 1) {
          return Promise.resolve(jsonResponse(SAMPLE_RUNS));
        }
        return Promise.resolve(
          jsonResponse({
            items: [
              {
                job_id: "run_queued_3",
                capability_id: "csv-cleaner",
                status: "killed",
                interactive: false,
                exit_code: null,
                queued_at: "2026-11-28T11:05:01Z",
                started_at: null,
                finished_at: "2026-11-28T11:05:05Z",
              },
            ],
            active_count: 1,
            max_concurrent: 5,
            queued_count: 0,
            max_queued: 50,
          }),
        );
      }
      if (url === "/api/runs/run_queued_3" && init?.method === "DELETE") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<CatalogPage refreshKey={0} />);

    await waitFor(() => {
      expect(screen.getByText("1 / 50 queued")).toBeInTheDocument();
    });

    const summary = screen.getByText("Runs").closest("summary");
    if (summary !== null) {
      await user.click(summary);
    }

    const queuedRow = screen.getByRole("link", { name: "run_queued_3" }).closest("li");
    expect(queuedRow).not.toBeNull();
    if (queuedRow !== null) {
      await user.click(within(queuedRow).getByRole("button", { name: "Cancel" }));
    }

    expect(confirmSpy).toHaveBeenCalledWith("Cancel queued job run_queued_3?");
    await waitFor(() => {
      expect(screen.getByText("0 / 50 queued")).toBeInTheDocument();
    });
    expect(fetchSpy).toHaveBeenCalledWith("/api/runs/run_queued_3", { method: "DELETE" });
  });
});
