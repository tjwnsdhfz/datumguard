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

test("header order never changes inches and a header alone cannot prove geometry", async ({ page }) => {
  await page.goto("/dxf-units.html");
  const measurement = "9\n$MEASUREMENT\n70\n1\n";
  const inches = "9\n$INSUNITS\n70\n1\n";
  for (const tags of [measurement + inches, inches + measurement]) {
    await openFile(page, header(tags));
    await expect(page.locator("#evidence")).toHaveText("$INSUNITS = 1 · $MEASUREMENT = 1");
    await page.locator("#length").fill("10");
    await expect(page.locator("#equiv")).toHaveText("10 in ≈ 254 mm");
    await expect(page.locator("#scope")).toContainText("No complete ENTITIES");
  }
  await openFile(page, header(measurement));
  await expect(page.locator("#unit")).toHaveText("No unit declared");
  await expect(page.locator("#equiv")).toBeEmpty();
  await openFile(page, header(measurement + "9\n$INSUNITS\n70\n0\n"));
  await expect(page.locator("#unit")).toHaveText("Unitless");
  await expect(page.locator("#equiv")).toBeEmpty();
});

test("detect reversed bounds without declaring an empty or truncated file valid", async ({ page }) => {
  await page.goto("/dxf-units.html");
  const h = header("9\n$INSUNITS\n70\n4\n9\n$EXTMIN\n10\n1e20\n9\n$EXTMAX\n10\n-1e20\n");
  const source = h.replace("0\nEOF", "0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF");
  await openFile(page, source);
  await expect(page.locator("#scope")).toContainText("Empty ENTITIES");
  await expect(page.locator("#scope")).toContainText("Automatic fit");
  await openFile(page, source.replace("ENTITIES\n", "ENTITIES\n0\nLINE\n8\n0\n"));
  await expect(page.locator("#scope")).toContainText("Geometry not verified");
  await openFile(page, h.replace("0\nEOF", "999\n" + "x".repeat(1024*1024) + "\n0\nEOF"));
  await expect(page.locator("#scope")).toContainText("Entity presence unknown");
  await page.locator("#lang").click();
  await expect(page.locator("#scope")).toContainText("자동 맞춤");
  await page.locator("#reset").click();
  await expect(page.locator("#scope")).toBeEmpty();
});

test("the self-contained fixture kit downloads without a network", async ({ page }) => {
  await page.goto("/dxf-units.html");
  await page.context().setOffline(true);
  const pending = page.waitForEvent("download");
  await page.locator("#kit").click();
  const kit = await pending;
  expect(kit.suggestedFilename()).toBe("DatumGuard-DXF-reference.zip");
  expect(await kit.failure()).toBeNull();
});
