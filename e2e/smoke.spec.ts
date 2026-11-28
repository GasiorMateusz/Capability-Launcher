import { expect, test } from "@playwright/test";

test("smoke: /api/health returns ok and / renders Capability Launcher", async ({
  page,
  request,
}) => {
  const healthResponse = await request.get("/api/health");
  expect(healthResponse.status()).toBe(200);
  await expect(healthResponse.json()).resolves.toEqual({ status: "ok" });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Capability Launcher" })).toBeVisible();
  await expect(page.getByText("ok", { exact: true })).toBeVisible();
});
