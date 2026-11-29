import path from "node:path";
import { type Download, expect, test } from "@playwright/test";

const REPO_ROOT = path.resolve(__dirname, "..");
const PACKAGES_DIR = path.join(REPO_ROOT, "test", "packages");
const INVALID_PACKAGES_DIR = path.join(REPO_ROOT, "test", "invalid_packages");
const SAMPLE_INPUTS_DIR = path.join(REPO_ROOT, "test", "sample_inputs");

async function readDownloadText(download: Download): Promise<string> {
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString("utf-8");
}

async function uploadPackageViaUi(
  page: import("@playwright/test").Page,
  zipPath: string,
): Promise<void> {
  await page.getByRole("button", { name: "Upload Capability" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await dialog.locator('input[type="file"]').setInputFiles(zipPath);
  await dialog.getByRole("button", { name: "Upload Capability" }).click();
  await expect(dialog).toBeHidden();
}

test.describe("Scenario 3 & 4: Async venv Build, File Staging, SSE, Kill, 409 & 429 Guards", () => {
  test("Scenario 3: csv-cleaner async venv build + file staging run + artifacts, and build-fail-pip diagnostics", async ({
    page,
  }) => {
    test.setTimeout(120_000);

    await page.goto("/");
    await uploadPackageViaUi(page, path.join(PACKAGES_DIR, "csv-cleaner.zip"));

    // Navigate to csv-cleaner detail page and wait for building -> ready via UI polling
    await page.getByRole("link", { name: "CSV Cleaner" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/csv-cleaner$/);
    await expect(page.locator(".detail-header-card .status-badge")).toHaveText("ready", {
      timeout: 90_000,
    });

    // Attach dirty_sample.csv, set/verify form params, and submit run
    const fileInput = page.locator('input[name="input_file"]');
    await expect(fileInput).toBeVisible();
    await fileInput.setInputFiles(path.join(SAMPLE_INPUTS_DIR, "dirty_sample.csv"));
    await page.locator('input[name="delimiter"]').fill(",");
    await expect(page.locator('input[name="trim_whitespace"]')).toBeChecked();
    await expect(page.locator('input[name="drop_empty_rows"]')).toBeChecked();
    await page.getByRole("button", { name: "Run Capability" }).click();

    // Redirects to #/capabilities/csv-cleaner/runs/:jobId
    await expect(page).toHaveURL(/#\/capabilities\/csv-cleaner\/runs\/[a-zA-Z0-9_-]+$/);

    // Live SSE output in <pre> and completed exit status (exit_code: 0)
    const logPre = page.getByLabel("Execution log output");
    await expect(logPre).toContainText("[done] Cleaned 4 rows -> output/cleaned.csv", {
      timeout: 30_000,
    });
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("completed", {
      timeout: 15_000,
    });
    await expect(page.locator(".run-header-card .metadata-grid")).toContainText("0");

    // Download .log and verify contents
    const [logDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", { name: "Download .log" }).click(),
    ]);
    const logContent = await readDownloadText(logDownload);
    expect(logContent).toContain("[read] Processing");
    expect(logContent).toContain("[done] Cleaned 4 rows -> output/cleaned.csv");

    // Download output/cleaned.csv artifact and verify contents
    const cleanedLink = page.locator(".artifacts-list a", { hasText: "cleaned.csv" });
    await expect(cleanedLink).toBeVisible();
    const [csvDownload] = await Promise.all([
      page.waitForEvent("download"),
      cleanedLink.click(),
    ]);
    const csvContent = (await readDownloadText(csvDownload)).replace(/\r\n/g, "\n").trim();
    expect(csvContent).toBe(
      [
        "id,name,role,status",
        "1,Alice,Platform Eng,active",
        "2,Bob,Ops,pending",
        "3,Charlie,QA,active",
      ].join("\n"),
    );

    // Upload build-fail-pip.zip and verify build_failed + pip stderr (build_error)
    await page.getByRole("link", { name: "Capability Launcher" }).click();
    await uploadPackageViaUi(page, path.join(INVALID_PACKAGES_DIR, "build-fail-pip.zip"));
    await page.getByRole("link", { name: "Broken Pip Dependency" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/build-fail-pip$/);

    await expect(page.locator(".detail-header-card .status-badge")).toHaveText("build_failed", {
      timeout: 90_000,
    });
    await expect(page.locator(".build-failed-panel [role='alert']")).toContainText(
      "Environment build failed",
    );
    await expect(page.locator("pre.build-error-log")).toContainText(
      /nonexistent-capability-launcher-pkg-99999|No matching distribution/i,
    );

    // Cleanup uploaded test capabilities
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);

    await page.getByRole("link", { name: "CSV Cleaner" }).click();
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);
  });

  test("Scenario 4: active run 409 conflict guards, UI kill, and 429 concurrency limit", async ({
    page,
    request,
  }) => {
    await page.goto("/");
    await uploadPackageViaUi(page, path.join(PACKAGES_DIR, "stream-countdown.zip"));

    // Start an active run of stream-countdown (steps=30, delay_seconds=0.5 => ~15s)
    await page.getByRole("link", { name: "Stream Countdown & Signal Probe" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/stream-countdown$/);

    await page.locator('input[name="steps"]').fill("30");
    await page.locator('input[name="delay_seconds"]').fill("0.5");
    await page.getByRole("button", { name: "Run Capability" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/stream-countdown\/runs\/[a-zA-Z0-9_-]+$/);
    const firstRunUrl = page.url();

    // Ensure SSE has delivered initial tick and run is active
    await expect(page.getByLabel("Execution log output")).toContainText("[stdout] tick 1/30");
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("running");

    // Navigate back to capability detail while active -> verify 409 Conflict on Delete & Update
    await page.getByRole("link", { name: "Back to Capability" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/stream-countdown$/);

    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page.locator(".detail-header-card [role='alert']")).toContainText(/active|running/i);

    await page.getByRole("button", { name: "Update Package" }).click();
    const updateDialog = page.getByRole("dialog");
    await expect(updateDialog).toBeVisible();
    await updateDialog
      .locator('input[type="file"]')
      .setInputFiles(path.join(PACKAGES_DIR, "stream-countdown.zip"));
    await updateDialog.getByRole("button", { name: "Update Package" }).click();
    await expect(updateDialog.getByRole("alert")).toContainText(/active|running/i);
    await updateDialog.getByRole("button", { name: "Cancel" }).click();
    await expect(updateDialog).toBeHidden();

    // Return to run monitor and kill via window.confirm -> status becomes killed, capacity freed
    await page.goto(firstRunUrl);
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("running");
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Kill" }).click();
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("killed");
    await expect(page.getByRole("button", { name: "Kill" })).toHaveCount(0);

    const afterKillRunsResp = await request.get("/api/runs");
    const afterKillRuns = (await afterKillRunsResp.json()) as {
      active_count: number;
      max_concurrent: number;
    };
    expect(afterKillRuns.active_count).toBe(0);
    const maxConcurrent = afterKillRuns.max_concurrent;
    expect(maxConcurrent).toBe(2);

    // Fill all MAX_CONCURRENT_EXECUTIONS slots via UI runs
    for (let i = 0; i < maxConcurrent; i += 1) {
      await page.goto("/#/capabilities/stream-countdown");
      await page.locator('input[name="steps"]').fill("40");
      await page.locator('input[name="delay_seconds"]').fill("0.5");
      await page.getByRole("button", { name: "Run Capability" }).click();
      await expect(page).toHaveURL(/#\/capabilities\/stream-countdown\/runs\/[a-zA-Z0-9_-]+$/);
    }

    // Attempt one more run in UI -> inline 429 detail error banner displayed & inputs preserved
    await page.goto("/#/capabilities/stream-countdown");
    await page.locator('input[name="steps"]').fill("17");
    await page.locator('input[name="delay_seconds"]').fill("0.25");
    await page.locator('input[name="exit_code"]').fill("3");
    await page.getByRole("button", { name: "Run Capability" }).click();

    await expect(page.locator(".parameter-form [role='alert']")).toContainText(
      /concurrent|limit|capacity|maximum/i,
    );
    await expect(page.locator('input[name="steps"]')).toHaveValue("17");
    await expect(page.locator('input[name="delay_seconds"]')).toHaveValue("0.25");
    await expect(page.locator('input[name="exit_code"]')).toHaveValue("3");

    // Kill active runs from Catalog Runs Panel so capacity returns to 0 and server cleans up
    await page.getByRole("link", { name: "Capability Launcher" }).click();
    await expect(page).toHaveURL(/#\/$/);
    const runsPanel = page.locator("details.runs-panel");
    await runsPanel.locator("summary").click();
    await expect(runsPanel).toContainText(`${String(maxConcurrent)} / ${String(maxConcurrent)} active`);

    for (let i = 0; i < maxConcurrent; i += 1) {
      page.once("dialog", (d) => d.accept());
      await runsPanel.getByRole("button", { name: "Kill" }).first().click();
      await expect(runsPanel).toContainText(
        `${String(maxConcurrent - i - 1)} / ${String(maxConcurrent)} active`,
      );
    }

    // Delete stream-countdown cleanly once runs are stopped
    await page.getByRole("link", { name: "Stream Countdown & Signal Probe" }).click();
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);
  });

  test("Scenario 5: interactive-greeter live prompt flush and stdin delivery via Run Monitor", async ({
    page,
  }) => {
    await page.goto("/");
    await uploadPackageViaUi(page, path.join(PACKAGES_DIR, "interactive-greeter.zip"));

    await page.getByRole("link", { name: "Interactive Greeter & Param Echo" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/interactive-greeter$/);

    await page.locator('input[name="name"]').fill("E2E User");
    await page.locator('input[name="interactive"]').check();
    await page.getByRole("button", { name: "Run Capability" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/interactive-greeter\/runs\/[a-zA-Z0-9_-]+$/);

    const logPre = page.getByLabel("Execution log output");
    await expect(logPre).toContainText("Enter confirmation note (stdin):", { timeout: 15_000 });
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("running");

    const stdinInput = page.getByLabel("Standard input");
    await expect(stdinInput).toBeEnabled();
    await stdinInput.fill("e2e-stdin-note");
    await page.getByRole("button", { name: "Send", exact: true }).click();

    await expect(logPre).toContainText("[stdin-received] e2e-stdin-note", { timeout: 15_000 });
    await expect(page.locator(".run-header-card .status-badge")).toHaveText("completed", {
      timeout: 15_000,
    });
    await expect(stdinInput).toBeDisabled();

    const resultLink = page.locator(".artifacts-list a", { hasText: "result.json" });
    await expect(resultLink).toBeVisible();
    const [resultDownload] = await Promise.all([
      page.waitForEvent("download"),
      resultLink.click(),
    ]);
    const resultJson = JSON.parse(await readDownloadText(resultDownload)) as {
      stdin_reply: string | null;
    };
    expect(resultJson.stdin_reply).toBe("e2e-stdin-note");

    await page.getByRole("link", { name: "Back to Capability" }).click();
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);
  });
});
