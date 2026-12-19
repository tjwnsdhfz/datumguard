import { expect, test, type Page } from "@playwright/test";

test.use({ locale: "ko-KR" });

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

  // Scroll the drawing title past the viewport while keeping the result in view.
  const panel = page.locator("section").filter({ has: gap });
  await panel.evaluate((node) => window.scrollBy({ top: node.getBoundingClientRect().top + 155, behavior: "instant" }));
  await expect(gap).toBeInViewport();
  await expect(panel.getByRole("heading")).toBeInViewport({ ratio: 0.95 });
  await expect(panel.getByRole("heading")).toContainText("Export blocked");
  await expect(page.getByTestId("check-gap")).toContainText("View closed corner");
  await page.getByTestId("check-gap").click();
  await expect(page.getByTestId("check-closed")).toBeFocused();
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
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route(endpoint, (route) => route.abort(), { times: 1 });
  const failure = page.waitForEvent("requestfailed", (r) => r.url().endsWith("/api/v1/architecture/designs/run"));
  const check = page.getByTestId("check-closed");
  await check.click();
  await failure;
  await expect(check).toBeEnabled();
  await expect(check).toContainText("다시 요청");
  const panel = page.locator("section").filter({ has: check });
  await panel.evaluate((node) => window.scrollBy({ top: node.getBoundingClientRect().top + 155, behavior: "instant" }));
  await expect(panel.getByRole("heading")).toBeInViewport({ ratio: 0.95 });
  await expect(panel.getByRole("heading")).toContainText("요청 실패");
  await expect(page.getByTestId("result-closed").getByRole("link")).toHaveAttribute(
    "href", /^https:\/\/colab\.research\.google\.com\/gist\/tjwnsdhfz\//,
  );
  await expect(page.getByTestId("sample-download")).toBeHidden();
  expect((await runSample(page, "closed")).status).toBe("passed");
  await expect(page.getByTestId("sample-download")).toBeVisible();
});

test("the English URL works in Korean and switching keeps the check result", async ({ page }) => {
  await page.goto("/try/en");
  await expect(page.getByRole("heading", { name: "What if a wall stops 300 mm short?" })).toBeVisible();
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", /\/try\/en$/);
  await expect(page.getByRole("link", { name: /Run the DXF/ })).toHaveAttribute("href", /datumguard-cad-checks\.ipynb$/);
  await runSample(page, "closed");
  await page.getByRole("button", { name: "한국어" }).click();
  await expect(page.getByTestId("result-closed")).toContainText("검사 통과");
  await expect(page.getByTestId("sample-download")).toBeVisible();
});

test.describe("international visitors on existing links", () => {
  test.use({ locale: "en-GB" });
  test("offers English on /try with a Korean switch", async ({ page }) => {
    await page.goto("/try");
    await expect(page.locator("main")).toHaveAttribute("lang", "en");
    await page.getByRole("button", { name: "한국어" }).click();
    await expect(page.locator("main")).toHaveAttribute("lang", "ko");
  });
});
