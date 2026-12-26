import { chromium, expect } from "@playwright/test";
const base = "http://127.0.0.1:" + Number(process.argv[2] || 4375);
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/*", (route) => {
    if (
      !["/", "/logo.svg", "/frame", "/protocol.mjs", "/protocol.css"].some(
        (path) => route.request().url() === base + path,
      )
    ) {
      errors.push("unexpected network request");
      return route.abort();
    }
    return route.continue();
  });
  page.setDefaultTimeout(6000);
  const item = (i) => page.locator("#cases button").nth(i);
  const tab = (i) => page.locator("#tabs button").nth(i);
  const inside = (s) => page.frameLocator("iframe").locator(s);
  const view = page.locator("#view");
  for (const width of [1320, 390]) {
    await page.setViewportSize({ width, height: 884 });
    await page.goto(base);
    await expect(inside("#total")).toHaveText("30 集");
    await expect(page.locator("iframe")).toHaveAttribute(
      "sandbox",
      "allow-scripts",
    );
    await expect(inside("#chart svg")).toBeVisible();
    await page.screenshot({
      path: ".tmp/protocol-" + width + ".png",
      fullPage: true,
    });
    await inside("#next").click();
    await expect(inside("#total")).toHaveText("20 集");
    await page.locator("#reload").click();
    await expect(inside("#total")).toHaveText("30 集");
    await tab(2).click();
    await expect(view).toContainText("otaku-artifact-v1");
    await expect(view).toContainText("data-chart");
    await tab(3).click();
    await expect(view).toHaveText("[HTML 作品：观影周报]");
    await tab(4).click();
    await expect(view).toContainText("first_line");
    await tab(1).click();
    await expect(view).toContainText("<script>");
    await expect(view.locator("script,iframe")).toHaveCount(0);
    await item(1).click();
    await tab(0).click();
    await inside("#switch").click();
    await expect(inside("#skyTitle")).toHaveText("日出");
    for (const [index, text] of [
      [2, "GenUI"],
      [3, "<button>收藏</button>"],
      [4, "缺少结尾围栏"],
      [5, "同一回答"],
    ]) {
      await item(index).click();
      await expect(view).toContainText(text);
      await expect(page.locator("iframe")).toHaveCount(0);
    }
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    console.log("PASS", width);
  }
  expect(errors).toEqual([]);
} finally {
  await browser.close();
}
