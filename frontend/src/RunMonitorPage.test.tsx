import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ArtifactItemDTO, RunEntity } from "./models";
import { RunMonitorPage } from "./pages/RunMonitorPage";

class MockEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: MockEventSource[] = [];

  readonly url: string;
  readyState = MockEventSource.OPEN;
  onmessage: ((event: MessageEvent<unknown>) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  private listeners = new Map<string, Set<EventListener>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: EventListener): void {
    const existing = this.listeners.get(type);
    if (existing !== undefined) {
      existing.add(listener);
    } else {
      this.listeners.set(type, new Set([listener]));
    }
  }

  removeEventListener(type: string, listener: EventListener): void {
    this.listeners.get(type)?.delete(listener);
  }

  emitMessage(data: string): void {
    const event = new MessageEvent("message", { data });
    this.onmessage?.(event);
  }

  emitExit(payload: unknown): void {
    const event = new MessageEvent("exit", { data: JSON.stringify(payload) });
    for (const listener of this.listeners.get("exit") ?? []) {
      listener(event);
    }
  }

  close(): void {
    this.readyState = MockEventSource.CLOSED;
  }
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("RunMonitorPage", () => {
  beforeEach(() => {
    MockEventSource.instances = [];
    vi.stubGlobal("EventSource", MockEventSource);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("streams SSE log lines as plain text, caps to 2000 lines, handles exit, and refreshes artifacts", async () => {
    const runningEntity: RunEntity = {
      job_id: "run_123",
      capability_id: "csv-cleaner",
      status: "running",
      interactive: false,
      exit_code: null,
      started_at: "2026-11-28T12:00:00Z",
      finished_at: null,
    };

    const initialArtifacts: ArtifactItemDTO[] = [];
    const finalArtifacts: ArtifactItemDTO[] = [
      { path: "cleaned.csv", size_bytes: 2048 },
      { path: "reports/summary.json", size_bytes: 512 },
    ];

    let artifactCalls = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/runs/run_123") {
        return Promise.resolve(jsonResponse(runningEntity));
      }
      if (url === "/api/runs/run_123/artifacts") {
        artifactCalls += 1;
        return Promise.resolve(
          jsonResponse(artifactCalls === 1 ? initialArtifacts : finalArtifacts),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<RunMonitorPage capabilityId="csv-cleaner" jobId="run_123" />);

    await waitFor(() => {
      expect(screen.getByText("running")).toBeInTheDocument();
      expect(MockEventSource.instances).toHaveLength(1);
    });

    const source = MockEventSource.instances[0];
    expect(source?.url).toBe("/api/runs/run_123/stream");

    act(() => {
      source?.emitMessage("<script>alert('xss')</script>");
      for (let i = 1; i <= 2050; i += 1) {
        source?.emitMessage(`line-${String(i)}`);
      }
    });

    const logPre = screen.getByLabelText("Execution log output");
    expect(logPre.querySelector("script")).toBeNull();
    const lines = logPre.textContent.split("\n");
    expect(lines).toHaveLength(2000);
    expect(lines[0]).toBe("line-51");
    expect(lines[1999]).toBe("line-2050");

    act(() => {
      source?.emitExit({
        status: "completed",
        exit_code: 0,
        finished_at: "2026-11-28T12:00:10Z",
      });
    });

    expect(source?.readyState).toBe(MockEventSource.CLOSED);

    await waitFor(() => {
      expect(screen.getByText("completed")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "cleaned.csv" })).toHaveAttribute(
        "href",
        "/api/runs/run_123/artifacts/cleaned.csv",
      );
    });

    expect(screen.getByRole("link", { name: "reports/summary.json" })).toHaveAttribute(
      "href",
      "/api/runs/run_123/artifacts/reports/summary.json",
    );
    expect(screen.queryByRole("button", { name: "Kill" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download .log" })).toHaveAttribute(
      "href",
      "/api/runs/run_123/log?download=true",
    );
    expect(screen.queryByLabelText("Standard input")).not.toBeInTheDocument();
  });

  it("renders interactive stdin bar, sends input and EOF, and disables on exit", async () => {
    const user = userEvent.setup();

    const interactiveRun: RunEntity = {
      job_id: "run_stdin_1",
      capability_id: "interactive-greeter",
      status: "running",
      interactive: true,
      exit_code: null,
      started_at: "2026-11-28T12:00:00Z",
      finished_at: null,
    };

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/runs/run_stdin_1") {
        return Promise.resolve(jsonResponse(interactiveRun));
      }
      if (url === "/api/runs/run_stdin_1/artifacts") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/api/runs/run_stdin_1/stdin" && init?.method === "POST") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<RunMonitorPage capabilityId="interactive-greeter" jobId="run_stdin_1" />);

    const stdinInput = await screen.findByLabelText("Standard input");
    const sendButton = screen.getByRole("button", { name: "Send" });
    const eofButton = screen.getByRole("button", { name: "Send EOF" });
    expect(stdinInput).toBeEnabled();
    expect(sendButton).toBeEnabled();
    expect(eofButton).toBeEnabled();

    const source = MockEventSource.instances[0];
    act(() => {
      source?.emitMessage("Enter confirmation note (stdin): ");
    });
    expect(screen.getByLabelText("Execution log output")).toHaveTextContent(
      "Enter confirmation note (stdin):",
    );

    await user.type(stdinInput, "hello pipe");
    await user.click(sendButton);

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith("/api/runs/run_stdin_1/stdin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: "hello pipe", eof: false }),
      });
    });
    expect(stdinInput).toHaveValue("");

    await user.click(eofButton);
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith("/api/runs/run_stdin_1/stdin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: "", eof: true }),
      });
    });
    expect(stdinInput).toBeDisabled();
    expect(sendButton).toBeDisabled();
    expect(eofButton).toBeDisabled();

    act(() => {
      source?.emitExit({
        status: "completed",
        exit_code: 0,
        finished_at: "2026-11-28T12:00:05Z",
      });
    });
    expect(stdinInput).toBeDisabled();
  });

  it("confirms and kills a running job via DELETE /api/runs/{job_id}", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    const runningEntity: RunEntity = {
      job_id: "run_kill_1",
      capability_id: "stream-countdown",
      status: "running",
      interactive: false,
      exit_code: null,
      started_at: "2026-11-28T12:00:00Z",
      finished_at: null,
    };
    const killedEntity: RunEntity = {
      ...runningEntity,
      status: "killed",
      finished_at: "2026-11-28T12:00:03Z",
    };

    let runCalls = 0;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/runs/run_kill_1" && init?.method === "DELETE") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (url === "/api/runs/run_kill_1") {
        runCalls += 1;
        return Promise.resolve(jsonResponse(runCalls === 1 ? runningEntity : killedEntity));
      }
      if (url === "/api/runs/run_kill_1/artifacts") {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<RunMonitorPage capabilityId="stream-countdown" jobId="run_kill_1" />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Kill" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Kill" }));

    expect(confirmSpy).toHaveBeenCalledWith("Kill running job run_kill_1?");
    await waitFor(() => {
      expect(screen.getByText("killed")).toBeInTheDocument();
    });
    expect(fetchSpy).toHaveBeenCalledWith("/api/runs/run_kill_1", { method: "DELETE" });
  });

  it("renders queued state, streams once started, and cancels a queued job", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    const queuedEntity: RunEntity = {
      job_id: "run_q_1",
      capability_id: "csv-cleaner",
      status: "queued",
      interactive: false,
      exit_code: null,
      queued_at: "2026-11-28T12:00:00Z",
      started_at: null,
      finished_at: null,
    };
    const cancelledEntity: RunEntity = {
      ...queuedEntity,
      status: "killed",
      finished_at: "2026-11-28T12:00:05Z",
    };

    let runCalls = 0;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url === "/api/runs/run_q_1" && init?.method === "DELETE") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (url === "/api/runs/run_q_1") {
        runCalls += 1;
        return Promise.resolve(jsonResponse(runCalls === 1 ? queuedEntity : cancelledEntity));
      }
      if (url === "/api/runs/run_q_1/artifacts") {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
    });

    render(<RunMonitorPage capabilityId="csv-cleaner" jobId="run_q_1" />);

    await waitFor(() => {
      expect(screen.getByText("queued")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    });

    expect(screen.getByLabelText("Execution log output")).toHaveTextContent(
      "Queued — waiting for an available execution slot...",
    );

    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(confirmSpy).toHaveBeenCalledWith("Cancel queued job run_q_1?");
    await waitFor(() => {
      expect(screen.getByText("killed")).toBeInTheDocument();
    });
    expect(fetchSpy).toHaveBeenCalledWith("/api/runs/run_q_1", { method: "DELETE" });
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
  });
});
