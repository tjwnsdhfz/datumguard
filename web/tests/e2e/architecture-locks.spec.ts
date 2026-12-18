import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";

async function run(page: Page) {
  const requested = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/api/v1/architecture/designs/run"));
  await page.getByTestId("architecture-run-verification").click();
  const response = await requested;
  expect(response.ok()).toBeTruthy();
  return { input: response.request().postDataJSON(), output: await response.json() };
}

test("custom project requires explicit targets, rotates the column and verifies actual DXF dimensions", async ({ page }) => {
  await page.goto("/");
  const corners = [[0, 0], [6300, 0], [6300, 4500], [0, 4500]];
  const draft = {
    presetId: "architecture-studio", projectName: "Review bay", revision: "C", snap: 100,
    grids: [], openings: [],
    walls: corners.map((start, i) => ({
      id: `bay-${i}`, start, end: corners[(i + 1) % 4], thickness: 150, wall_type: "exterior",
    })),
    columns: [{ id: "post-08", type: "rectangular_column", center: [1100, 1300], width: 600, depth: 300, rotation_deg: 30 }],
    roomSeeds: [{ id: "store", name: "Storage", point: [3200, 2100] }],
  };
  await page.getByLabel("작업 파일 선택", { exact: true }).setInputFiles({
    name: "bay.json", mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify({ format: "datumguard-architecture", version: 1, draft })),
  });
  await page.getByRole("button", { name: "이 작업 열기", exact: true }).click();
  const column = page.locator('[data-column-id="post-08"]');
  await expect(column).toHaveAttribute("transform", "rotate(-30 1100 6700)");
  await page.getByTestId("architecture-inspector-rotation").fill("42.5");
  await expect(column).toHaveAttribute("transform", "rotate(-42.5 1100 6700)");
  await expect(page.getByTestId("architecture-run-verification")).toBeDisabled();
  await expect(page.getByTestId("architecture-locks")).toContainText("walls.bay-0.length");
  await page.getByTestId("architecture-confirm-locks").click();
  const { input, output } = await run(page);
  expect(input.constraints.find((item: { type: string }) => item.type === "exterior_closed_loop").entity_ids)
    .toEqual(["bay-0", "bay-1", "bay-2", "bay-3"]);
  expect(input.columns[0].rotation_deg).toBe(42.5);
  expect(output.status).toBe("passed");
  expect(output.measurements).toHaveLength(12);
  expect(output.measurements.every((item: { passed: boolean }) => item.passed)).toBeTruthy();
  await expect(page.getByTestId("architecture-download")).toBeEnabled();
  await page.getByTestId("architecture-inspector-width").fill("610");
  await expect(page.getByTestId("architecture-download")).toBeDisabled();
  const changed = await run(page);
  expect(changed.input.dimensions).toEqual(input.dimensions);
  expect(changed.output.violations).toContainEqual(expect.objectContaining({
    code: "DG_ARCH_LOCKED_DIMENSION_CONFLICT",
    details: expect.objectContaining({ path: "columns.post-08.width", target: 600, actual: 610 }),
  }));
  expect(changed.output.bundle_base64).toBeNull();
  const saving = page.waitForEvent("download");
  await page.getByRole("button", { name: "작업 파일 저장", exact: true }).click();
  const download = await saving;
  const file = JSON.parse(await readFile(await download.path(), "utf8"));
  expect(file.draft.dimensions).toEqual(input.dimensions);
  expect(file.draft.columns[0].rotation_deg).toBe(42.5);
});

test("editing a sample column cannot silently rewrite its locked 4000 mm target", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("architecture-preset-studio").click();
  await page.getByTestId("architecture-inspector-center-x").fill("8000");
  const { output } = await run(page);
  expect(output.violations).toContainEqual(expect.objectContaining({
    code: "DG_ARCH_LOCKED_DIMENSION_CONFLICT",
    details: expect.objectContaining({ path: "columns.column-a.center.0", target: 4000, actual: 8000 }),
  }));
  await expect(page.getByTestId("architecture-download")).toBeDisabled();
});
