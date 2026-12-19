import { expect, test, type Page } from "@playwright/test";

test.use({ locale: "en-US" });

function header(code: string) {
  return "  0\nSECTION\n2\nHEADER\n999\nnote\n" + code + "0\nENDSEC\n0\nEOF\n";
}

async function openFile(page: Page, body: string, name = "private-project.DXF") {
  await page.locator("#file").setInputFiles({ name, mimeType: "application/dxf", buffer: Buffer.from(body) });
}

test("a text DXF stays local and converts on a phone in both languages", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 840 });
  await page.goto("/dxf-units.html");
  const requests: string[] = [];
  page.on("request", (request) => requests.push(request.url()));
  await page.context().setOffline(true);
  await page.locator("#sample").click();
  await expect(page.locator("#equiv")).toHaveText("1000 in ≈ 25400 mm");
  await openFile(page, "\uFEFF" + header("9\n$INSUNITS\n 70\n 4\n").replaceAll("\n", "\r\n"));
  await expect(page.locator("#unit")).toHaveText("Millimetres (mm)");
  await page.locator("#target").selectOption("in");
  await page.locator("#length").fill("254");
  await expect(page.locator("#equiv")).toHaveText("254 mm ≈ 10 in");
  await page.locator("#lang").click();
  await expect(page.locator("#unit")).toHaveText("밀리미터 (mm)");
  await expect(page.locator("body")).not.toContainText("private-project");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.locator("#reset").click();
  await expect(page.locator("#equiv")).toBeEmpty();
  expect(requests).toEqual([]);
});

test("ambiguous, unsupported, and truncated headers clear any prior conversion", async ({ page }) => {
  await page.goto("/dxf-units.html");
  const tag = "9\n$INSUNITS\n70\n";
  for (const [body, message] of [
    [header(""), "No unit declared"],
    [header(tag+"0\n"), "Unitless"],
    [header(tag+"42\n"), "Other unit code"],
    [header(tag+"4\n"+tag+"6\n"), "Inconclusive"],
    [header(tag+"4\n70\n1\n"), "Inconclusive"],
    [header(tag+"4.2\n"), "Inconclusive"],
    [header(tag+"4\n").split("ENDSEC")[0], "Inconclusive"],
    [header("999\n"+"x".repeat(1024*1024)+"\n"+tag+"1\n"), "Inconclusive"],
    ["AutoCAD Binary DXF\r\n\x1a\0", "Unsupported format"],
    ["AC1027", "Unsupported format"],
  ]) {
    await page.locator("#sample").click();
    await openFile(page, body);
    await expect(page.locator("#unit")).toHaveText(message);
    await expect(page.locator("#equiv")).toBeEmpty();
    await expect(page.locator("#length")).toBeDisabled();
  }
});

test("the wall example links to the standalone tool and offline download", async ({ page }) => {
  await page.goto("/try/en");
  await expect(page.locator('a[href="/dxf-units.html"]')).toHaveCount(2);
  const download = page.waitForEvent("download");
  await page.locator('a[download="DatumGuard-DXF-units.html"]').click();
  expect((await download).suggestedFilename()).toBe("DatumGuard-DXF-units.html");
});
