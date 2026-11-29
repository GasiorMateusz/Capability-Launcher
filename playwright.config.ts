import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { defineConfig } from "@playwright/test";

const port = 18080;
const baseURL = `http://127.0.0.1:${String(port)}`;

const dataDir =
  process.env.PLAYWRIGHT_DATA_DIR ??
  fs.mkdtempSync(path.join(os.tmpdir(), "capability-launcher-e2e-"));
process.env.PLAYWRIGHT_DATA_DIR = dataDir;

const backendDir = path.join(__dirname, "backend");
const backendPython =
  process.platform === "win32"
    ? path.join(backendDir, ".venv", "Scripts", "python.exe")
    : path.join(backendDir, ".venv", "bin", "python");

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  timeout: 60_000,
  reporter: "list",
  globalTeardown: "./e2e/global-teardown.ts",
  use: {
    baseURL,
    trace: "on-first-retry",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { browserName: "chromium" },
    },
  ],
  webServer: {
    command: `"${backendPython}" -m uvicorn app.main:app --host 127.0.0.1 --port ${String(port)}`,
    cwd: backendDir,
    url: `${baseURL}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      DATA_DIR: dataDir,
      HOST: "127.0.0.1",
      PORT: String(port),
      LOG_LEVEL: "INFO",
      MAX_CONCURRENT_EXECUTIONS: "2",
      MAX_QUEUED_RUNS: "0",
      BUILD_TIMEOUT_SECONDS: "120",
      EXECUTION_TIMEOUT_SECONDS: "60",
      MAX_UPLOAD_SIZE_MB: "50",
      SEED_TEST_EXAMPLES: "false",
    },
  },
});
