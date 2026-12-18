import { expect, test } from "@playwright/test";

test("plate notes cite exact text and cannot bypass confirmation via direct verification", async ({ page }) => {
  await page.goto("/plate");
  const note = page.getByLabel(/자연어 추가 조건/);
  const run = page.getByRole("button", { name: /DXF 생성 및 독립 검증/ });
  await expect(run).toBeEnabled();
  await note.fill("🧰 지름6mm 정도");
  await page.getByRole("button", { name: "조건 모호성 확인" }).click();
  const notice = page.getByTestId("plate-intent-confirmation");
  await notice.getByRole("button", { name: "메모에서 6mm 선택" }).click();
  await expect(note).toBeFocused();
  expect(await note.evaluate((el: HTMLTextAreaElement) =>
    el.value.slice(el.selectionStart, el.selectionEnd))).toBe("6mm");
  await note.fill("  Ø.25in");
  await run.click();
  await expect(notice).toContainText(".25in");
  const download = page.getByRole("button", { name: /검증 ZIP 받기/ });
  await expect(download).toBeDisabled();
  await note.fill("");
  await expect(notice).toHaveCount(0);
  await run.click();
  await expect(download).toBeEnabled();
});
