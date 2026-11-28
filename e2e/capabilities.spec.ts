import fs from "node:fs";
import path from "node:path";
import { type Download, expect, test } from "@playwright/test";

const REPO_ROOT = path.resolve(__dirname, "..");
const PACKAGES_DIR = path.join(REPO_ROOT, "test", "packages");
const INVALID_PACKAGES_DIR = path.join(REPO_ROOT, "test", "invalid_packages");

async function readDownloadBuffer(download: Download): Promise<Buffer> {
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks);
}

test.describe("Scenario 1 & 2: Catalog, Export, Upload Validation & Lifecycle", () => {
  test("Scenario 1: boot, seeding, updated_at desc sort, keyword/tag filters, detail view & zip export", async ({
    page,
    request,
  }) => {
    const healthResp = await request.get("/api/health");
    expect(healthResp.status()).toBe(200);
    await expect(healthResp.json()).resolves.toEqual({ status: "ok" });

    const capsResp = await request.get("/api/capabilities");
    expect(capsResp.status()).toBe(200);
    const apiCaps = (await capsResp.json()) as Array<{
      id: string;
      title: string;
      updated_at: string;
    }>;
    expect(apiCaps.length).toBeGreaterThanOrEqual(2);
    expect(apiCaps.map((c) => c.id)).toEqual(expect.arrayContaining(["hello-world", "text-stats"]));

    // Verify backend returns capabilities sorted by updated_at descending
    for (let i = 1; i < apiCaps.length; i += 1) {
      const prev = apiCaps[i - 1];
      const curr = apiCaps[i];
      if (prev && curr) {
        expect(Date.parse(prev.updated_at)).toBeGreaterThanOrEqual(Date.parse(curr.updated_at));
      }
    }

    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Capability Launcher" })).toBeVisible();

    const cards = page.locator("article.capability-card");
    await expect(cards).toHaveCount(apiCaps.length);

    // Verify UI card order matches updated_at descending order
    const renderedTitles = await cards.locator(".card-title a").allTextContents();
    expect(renderedTitles).toEqual(apiCaps.map((c) => c.title));

    // Keyword filter
    const searchInput = page.getByPlaceholder(
      "Search by title, description, ID, author, or tag...",
    );
    await searchInput.fill("Text Statistics");
    await expect(cards).toHaveCount(1);
    await expect(cards.first()).toContainText("Text Statistics");

    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(cards).toHaveCount(apiCaps.length);

    // Tag filter
    await page.getByLabel("Filter by tag").selectOption("text");
    await expect(cards).toHaveCount(1);
    await expect(cards.first()).toContainText("Text Statistics");

    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(cards).toHaveCount(apiCaps.length);

    // Detail view navigation
    await page.getByRole("link", { name: "Hello World" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/hello-world$/);
    await expect(page.getByRole("heading", { name: "Hello World" })).toBeVisible();
    await expect(page.locator(".detail-header-card")).toContainText("v1.0.0");
    await expect(page.locator(".detail-header-card")).toContainText("ready");
    await expect(page.locator(".metadata-grid")).toContainText("hello-world");
    await expect(page.locator(".metadata-grid")).toContainText("main.py");

    // Export .zip verification (valid ZIP bytes containing manifest.json)
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", { name: "Export .zip" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe("hello-world.zip");
    const zipBytes = await readDownloadBuffer(download);
    expect(zipBytes.subarray(0, 4).equals(Buffer.from([0x50, 0x4b, 0x03, 0x04]))).toBe(true);
    expect(zipBytes.includes(Buffer.from("manifest.json"))).toBe(true);
  });

  test("Scenario 2: upload validation (invalid vs valid), update to v2, and delete via confirm", async ({
    page,
    request,
  }) => {
    await page.goto("/");

    const initialCapsResp = await request.get("/api/capabilities");
    const initialCaps = (await initialCapsResp.json()) as Array<{ id: string }>;
    const initialCount = initialCaps.length;

    const dataDir = process.env.PLAYWRIGHT_DATA_DIR;
    expect(dataDir).toBeTruthy();

    // Open Upload dialog
    await page.getByRole("button", { name: "Upload Capability" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("heading", { name: "Upload Capability" })).toBeVisible();

    // Attempt upload with missing-manifest.zip -> inline 400 error, dialog stays open
    await dialog
      .locator('input[type="file"]')
      .setInputFiles(path.join(INVALID_PACKAGES_DIR, "missing-manifest.zip"));
    await dialog.getByRole("button", { name: "Upload Capability" }).click();
    await expect(dialog.getByRole("alert")).toContainText(/manifest\.json/i);
    await expect(dialog).toBeVisible();

    // Attempt upload with invalid-manifest.zip -> inline 422 error, catalog & disk remain clean
    await dialog
      .locator('input[type="file"]')
      .setInputFiles(path.join(INVALID_PACKAGES_DIR, "invalid-manifest.zip"));
    await dialog.getByRole("button", { name: "Upload Capability" }).click();
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(dialog).toBeVisible();

    const afterInvalidResp = await request.get("/api/capabilities");
    const afterInvalidCaps = (await afterInvalidResp.json()) as Array<{ id: string }>;
    expect(afterInvalidCaps).toHaveLength(initialCount);
    if (dataDir) {
      const capDirs = fs.readdirSync(path.join(dataDir, "capabilities"));
      expect(capDirs).toHaveLength(initialCount);
    }

    // Upload valid stdlib capability snapshot-probe.zip -> ready
    await dialog
      .locator('input[type="file"]')
      .setInputFiles(path.join(PACKAGES_DIR, "snapshot-probe.zip"));
    await dialog.getByRole("button", { name: "Upload Capability" }).click();
    await expect(dialog).toBeHidden();

    const probeCard = page
      .locator("article.capability-card")
      .filter({ hasText: "Update Lock & Rebuild Probe (v1)" });
    await expect(probeCard).toBeVisible();
    await expect(probeCard).toContainText("v1.0.0");
    await expect(probeCard).toContainText("ready");

    // Open detail view and update package with snapshot-probe-v2.zip
    await page.getByRole("link", { name: "Update Lock & Rebuild Probe (v1)" }).click();
    await expect(page).toHaveURL(/#\/capabilities\/snapshot-probe$/);

    await page.getByRole("button", { name: "Update Package" }).click();
    const updateDialog = page.getByRole("dialog");
    await expect(updateDialog).toBeVisible();
    await expect(updateDialog.getByRole("heading", { name: "Update Package" })).toBeVisible();

    await updateDialog
      .locator('input[type="file"]')
      .setInputFiles(path.join(PACKAGES_DIR, "snapshot-probe-v2.zip"));
    await updateDialog.getByRole("button", { name: "Update Package" }).click();
    await expect(updateDialog).toBeHidden();

    await expect(
      page.getByRole("heading", { name: "Update Lock & Rebuild Probe (v2)" }),
    ).toBeVisible();
    await expect(page.locator(".detail-header-card")).toContainText("v2.0.0");
    await expect(page.getByLabel("V2 Parameter")).toHaveValue("updated-value");

    // Delete via window.confirm -> removed from catalog & disk
    page.once("dialog", (confirmDialog) => confirmDialog.accept());
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page).toHaveURL(/#\/$/);
    await expect(
      page.getByRole("link", { name: "Update Lock & Rebuild Probe (v2)" }),
    ).toHaveCount(0);

    const afterDeleteResp = await request.get("/api/capabilities/snapshot-probe");
    expect(afterDeleteResp.status()).toBe(404);
    if (dataDir) {
      expect(fs.existsSync(path.join(dataDir, "capabilities", "snapshot-probe"))).toBe(false);
    }
  });
});
