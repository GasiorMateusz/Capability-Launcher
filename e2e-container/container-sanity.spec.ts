import path from "node:path";
import { type Download, expect, type Page, test } from "@playwright/test";

const REPO_ROOT = path.resolve(__dirname, "..");
const PACKAGES_DIR = path.join(REPO_ROOT, "test", "packages");
const SAMPLE_INPUTS_DIR = path.join(REPO_ROOT, "test", "sample_inputs");

async function readDownloadText(download: Download): Promise<string> {
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString("utf-8");
}

async function uploadPackageViaUi(page: Page, zipPath: string): Promise<void> {
  await page.getByRole("button", { name: "Upload Capability" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await dialog.locator('input[type="file"]').setInputFiles(zipPath);
  await dialog.getByRole("button", { name: "Upload Capability" }).click();
  await expect(dialog).toBeHidden();
}

test.describe("Linux Container Sanity E2E", () => {
  test("container boots healthy, serves React UI, runs seeded + venv capabilities, streams SSE, and kills process trees", async ({
    page,
    request,
  }) => {
    test.setTimeout(120_000);

    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const serverErrors: string[] = [];

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        consoleErrors.push(msg.text());
      }
    });
    page.on("pageerror", (error) => {
      pageErrors.push(error.message);
    });
    page.on("response", (response) => {
      if (response.status() >= 500) {
        serverErrors.push(`${String(response.status())} ${response.url()}`);
      }
    });

    // 1. Health & static SPA boot
    const healthResponse = await request.get("/api/health");
    expect(healthResponse.status()).toBe(200);
    await expect(healthResponse.json()).resolves.toEqual({ status: "ok" });

    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Capability Launcher" })).toBeVisible();
    await expect(page.getByText("ok", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Hello World" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Text Statistics" })).toBeVisible();

    // 2. Execute seeded stdlib capability, verify SSE logs + artifacts
    await page.getByRole("link", { name: "Text Statistics" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/text-stats$/);
    await expect(page.locator(".detail-header-card .status-badge")).toHaveText("ready");

    await page.locator('[name="text"]').fill("hello from linux container");
    await page.getByRole("button", { name: "Run Capability" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/text-stats\/runs\/[a-zA-Z0-9_-]+$/);

    await expect(page.getByLabel("Execution log output")).toContainText('"words": 4', {
      timeout: 30_000,
    });
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("completed", {
      timeout: 15_000,
    });

    const statsLink = page.locator(".artifacts-list a", { hasText: "stats.json" });
    await expect(statsLink).toBeVisible();
    const [statsDownload] = await Promise.all([
      page.waitForEvent("download"),
      statsLink.click(),
    ]);
    const statsJson = JSON.parse(await readDownloadText(statsDownload)) as {
      words: number;
      lines: number;
    };
    expect(statsJson.words).toBe(4);
    expect(statsJson.lines).toBe(1);

    // 3. Upload & run venv-backed capability inside Linux container
    await page.getByRole("link", { name: "Capability Launcher" }).click();
    await uploadPackageViaUi(page, path.join(PACKAGES_DIR, "csv-cleaner.zip"));
    await page.getByRole("link", { name: "CSV Cleaner" }).click();
    await expect(page.locator(".detail-header-card .status-badge")).toHaveText("ready", {
      timeout: 90_000,
    });

    await page
      .locator('input[name="input_file"]')
      .setInputFiles(path.join(SAMPLE_INPUTS_DIR, "dirty_sample.csv"));
    await page.getByRole("button", { name: "Run Capability" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/csv-cleaner\/runs\/[a-zA-Z0-9_-]+$/);
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("completed", {
      timeout: 30_000,
    });

    const cleanedLink = page.locator(".artifacts-list a", { hasText: "cleaned.csv" });
    await expect(cleanedLink).toBeVisible();
    const [csvDownload] = await Promise.all([
      page.waitForEvent("download"),
      cleanedLink.click(),
    ]);
    expect((await readDownloadText(csvDownload)).trim()).toContain("1,Alice,Platform Eng,active");

    await page.getByRole("link", { name: "Back to Capability" }).click();
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);

    // 4. Process-tree kill inside Linux container (os.killpg)
    await uploadPackageViaUi(page, path.join(PACKAGES_DIR, "process-tree-probe.zip"));
    await page.getByRole("link", { name: "Process Tree & Blast Radius Probe" }).click();
    await page.getByRole("button", { name: "Run Capability" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/process-tree-probe\/runs\/[a-zA-Z0-9_-]+$/);
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("running");

    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Kill" }).click();
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("killed", {
      timeout: 10_000,
    });

    await page.getByRole("link", { name: "Back to Capability" }).click();
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
