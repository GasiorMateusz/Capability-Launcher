import { defineConfig } from "@playwright/test";

const containerPort = process.env.CONTAINER_E2E_PORT ?? "18081";
const baseURL = process.env.CONTAINER_URL ?? `http://127.0.0.1:${containerPort}`;

export default defineConfig({
  testDir: "./e2e-container",
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  timeout: 120_000,
  reporter: "list",
  globalSetup: "./e2e-container/global-setup.ts",
  globalTeardown: "./e2e-container/global-teardown.ts",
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
});
