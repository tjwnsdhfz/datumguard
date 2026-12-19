import { expect, test, type Page } from "@playwright/test";

async function compareAndWait(page: Page) {
  const comparison = page.waitForResponse(
    (response) => response.url().endsWith("/api/v1/artifacts/compare")
      && response.request().method() === "POST",
  );
  await page.getByTestId("artifact-compare-button").click();
  expect((await comparison).ok()).toBeTruthy();
}

const sample = (name: string, x: number, units = 4) => ({
  name: name + ".dxf",
  mimeType: "application/dxf",
  buffer: Buffer.from([
    "0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1027",
    "9", "$INSUNITS", "70", String(units), "0", "ENDSEC",
    "0", "SECTION", "2", "TABLES", "0", "ENDSEC",
    "0", "SECTION", "2", "BLOCKS", "0", "ENDSEC",
    "0", "SECTION", "2", "ENTITIES", "0", "LINE", "5", "10",
    "100", "AcDbEntity", "8", "AUDIT", "100", "AcDbLine", "10", "0", "20", "0",
    "30", "0", "11", String(x), "21", "0", "31", "0", "0", "ENDSEC", "0", "EOF", "",
  ].join("\n"), "ascii"),
});

test("file and mode changes clear old evidence and downloads", async ({ page }) => {
  test.slow();
  await page.goto("/intake");
  const a = sample("first", 1200);
  const b = sample("second", 1300);
  await page.locator("#artifact-file").setInputFiles(a);
  await page.locator(".lab-upload-consent input").check();
  await page.getByTestId("artifact-audit-button").click();
  await expect(page.locator("#artifact-evidence-title")).toHaveText(a.name, {timeout: 25000});
  await page.locator("#artifact-file").setInputFiles(b);
  await expect(page.getByTestId("artifact-audit-results")).toHaveCount(0);
  await expect(page.getByText("DOWNLOAD AUDIT JSON")).toHaveCount(0);
  await page.locator("#artifact-tab-compare").click();
  await page.locator("#baseline-file").setInputFiles(a);
  await page.locator("#candidate-file").setInputFiles(b);
  await compareAndWait(page);
  const result = page.getByTestId("artifact-compare-results");
  await expect(result).toContainText("CHANGED", { timeout: 25000 });
  await page.locator("#candidate-file").setInputFiles(a);
  await expect(result).toHaveCount(0);
  await expect(page.getByText("DOWNLOAD COMPARISON JSON")).toHaveCount(0);
  await compareAndWait(page);
  await expect(result).toContainText("IDENTICAL", { timeout: 25000 });
  await page.locator("#artifact-tab-audit").click();
  await expect(result).toHaveCount(0);
  await expect(page.getByText("DOWNLOAD COMPARISON JSON")).toHaveCount(0);
});

test("a late response cannot replace the next file's result", async ({ page }) => {
  test.slow();
  await page.goto("/intake");
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let arrived!: () => void;
  const captured = new Promise<void>(resolve => { arrived = resolve; });
  let completed!: () => void;
  const delivered = new Promise<void>(resolve => { completed = resolve; });
  await page.route("**/api/v1/artifacts/audit", async route => {
    const response = await route.fetch();
    arrived();
    await gate;
    try { await route.fulfill({ response }); } finally { completed(); }
  }, { times: 1 });
  await page.locator("#artifact-file").setInputFiles(sample("old", 1200));
  await page.locator(".lab-upload-consent input").check();
  await page.getByTestId("artifact-audit-button").click();
  await captured;
  await page.locator("#artifact-file").setInputFiles(sample("new", 1320));
  await expect(page.getByTestId("artifact-audit-button")).toBeEnabled();
  await page.getByTestId("artifact-audit-button").click();
  await expect(page.locator("#artifact-evidence-title")).toHaveText("new.dxf", { timeout: 25000 });
  release();
  await delivered;
  await expect(page.locator("#artifact-evidence-title")).toHaveText("new.dxf");
  await expect(page.getByRole("alert").filter({ hasText: "REQUEST FAILED" })).toHaveCount(0);
});

test("equal coordinates with incompatible units require confirmation", async ({ page }) => {
  test.slow();
  await page.goto("/intake");
  await page.locator("#artifact-tab-compare").click();
  await page.locator("#baseline-file").setInputFiles(sample("mm", 10));
  await page.locator("#candidate-file").setInputFiles(sample("inch", 10, 1));
  await page.locator(".lab-upload-consent input").check();
  await compareAndWait(page);
  await expect(page.getByTestId("dxf-unit-warning")).toContainText("기준 치수", { timeout: 25000 });
  await expect(page.getByTestId("dxf-comparison-completeness")).toContainText("EQUALITY NOT CLAIMED");
});
