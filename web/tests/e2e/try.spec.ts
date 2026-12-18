import { expect, test, type Page } from "@playwright/test";

const endpoint = "**/api/v1/architecture/designs/run";

async function runSample(page: Page, sample: "gap" | "closed") {
  const pending = page.waitForResponse(
    (r) => r.url().endsWith("/api/v1/architecture/designs/run") && r.request().method() === "POST",
  );
  await page.getByTestId(`check-${sample}`).click();
  const response = await pending;
  expect(response.ok()).toBe(true);
  const { walls } = response.request().postDataJSON();
  expect(walls).toContainEqual(expect.objectContaining({
    id: "wall-north",
    end: [sample === "gap" ? 300 : 0, 8000],
  }));
  return response.json();
}

test("compares two real DXF checks and retains both results on a narrow screen", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/try");
  const download = page.getByTestId("sample-download");
  const gap = page.getByTestId("result-gap");
  await expect(download).toBeHidden();
  await expect(page.locator('a[href="https://github.com/tjwnsdhfz/datumguard"]').first()).toBeVisible();
  await page.getByRole("button", { name: "EN", exact: true }).click();

  const open = await runSample(page, "gap");
  expect(open.status).toBe("failed_verification");
  await expect(gap).toContainText("DG_ARCH_EXTERIOR_OPEN");
  await expect(download).toBeHidden();

  const closed = await runSample(page, "closed");
  expect(closed.status).toBe("passed");
  expect(closed.summary.gross_area_m2).toBe(96);
  await expect(page.getByTestId("result-closed")).toContainText(/96(?:\.0+)?\s*m²/);
  await expect(download).toBeVisible();
  await expect(gap).toContainText("DG_ARCH_EXTERIOR_OPEN");
  expect(await page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)))
    .toBeLessThanOrEqual(375);
});

test("a network interruption cannot unlock the sample and a fresh check can recover", async ({ page }) => {
  await page.goto("/try");
  await page.route(endpoint, (route) => route.abort(), { times: 1 });
  const failure = page.waitForEvent("requestfailed", (r) => r.url().endsWith("/api/v1/architecture/designs/run"));
  const check = page.getByTestId("check-closed");
  await check.click();
  await failure;
  await expect(check).toBeEnabled();
  await expect(page.getByTestId("sample-download")).toBeHidden();
  expect((await runSample(page, "closed")).status).toBe("passed");
  await expect(page.getByTestId("sample-download")).toBeVisible();
});
