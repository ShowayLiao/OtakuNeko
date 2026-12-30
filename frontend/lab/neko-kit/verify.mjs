// node lab/neko-kit/verify.mjs [port] against the local fixture server.
import { chromium, expect } from "@playwright/test";
let samples;
import { mkdir } from "node:fs/promises";
const base = "http://127.0.0.1:" + Number(process.argv[2] || 4371);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
await page.addInitScript(() =>
  Object.defineProperty(navigator, "clipboard", {
    value: {
      writeText: async (value) => {
        window.testCopy = value;
      },
    },
  }),
);
const errors = [];
page.setDefaultTimeout(4000);
page.on("pageerror", (e) => errors.push(e.message));
page.on("response", (res) => {
  if (res.status() >= 400) errors.push(res.url());
});
page.on("request", (req) => {
  if (!req.url().startsWith(base + "/")) errors.push(req.url());
});
const get = (selector) => page.locator(selector);
const shot = (name) => page.screenshot({ path: ".tmp/neko-" + name + ".png" });
async function open(name) {
  await page.goto(base + "/#" + name);
  samples ??= await page.evaluate(() =>
    Object.fromEntries(
      [...document.querySelectorAll("nav a")].map((a) => [
        a.hash.slice(1),
        a.textContent,
      ]),
    ),
  );
  await expect(get(".heading h1")).toHaveText(samples[name]);
}
try {
  await mkdir(".tmp", { recursive: true });
  await open("report");
  await shot("desktop");
  await get('[data-view="line"]').click();
  await expect(get("[data-chart] polyline")).toHaveCount(1);
  await get("#code").click();
  await expect(get("#source")).toContainText("Neko.chart");
  await get("#preview").click();
  await get('[data-width="375px"]').click();
  await expect(get("#work")).toHaveCSS("width", "375px");
  await get("#reset").click();
  await expect(get("[data-chart] rect")).toHaveCount(12);
  await get("#expand").click();
  await page.keyboard.press("Escape");
  await expect(get(".frame")).not.toHaveClass(/expanded/);
  await get('[data-width=""]').click();
  await get("#theme").click();
  await page.waitForFunction(
    () => !document.querySelector("#feedback").textContent,
  );
  await shot("dark");
  await get("#theme").click();
  await open("browse");
  await get("[data-pages] button").last().click();
  await expect(get(".media-card:visible")).toHaveCount(4);
  await get('[data-filter="科幻"]').click();
  await expect(get(".media-card:visible")).toHaveCount(3);
  await get("[data-sort]").selectOption("-score");
  await expect(get(".media-card:visible").first()).toContainText("昨日回声");
  await get("[data-search]").fill("无结果");
  await expect(get("[data-empty]")).toBeVisible();
  await get("[data-search]").fill("星轨");
  await expect(get(".media-card:visible")).toHaveCount(1);
  await open("progress");
  await get("[data-plus]").first().click();
  await expect(get("tbody tr").first()).toContainText("12/12");
  await open("library");
  await get("[data-open]").first().click();
  await expect(get("dialog[open]")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(get("dialog[open]")).toHaveCount(0);
  await open("random");
  const first = await get("[data-pick]:visible").innerText();
  await get("[data-random]").click();
  expect(await get("[data-pick]:visible").innerText()).not.toBe(first);
  await open("custom");
  const before = await get("canvas").evaluate((c) => c.toDataURL());
  await get(".space-art button").click();
  expect(await get("canvas").evaluate((c) => c.toDataURL())).not.toBe(before);
  await open("interactions");
  await get("[data-tab]").first().focus();
  await page.keyboard.press("ArrowRight");
  await expect(get("[data-panel]:visible")).toContainText("夜航灯塔");
  await get("[data-toggle]").click();
  await expect(get("[data-toggle]")).toHaveAttribute("aria-pressed", "true");
  await get("[data-menu] summary").click();
  await page.keyboard.press("Escape");
  await expect(get("[data-menu]")).not.toHaveAttribute("open", "");
  await get("#toast").click();
  await expect(get(".neko-toast")).toContainText("已加入收藏");
  await open("charts");
  await expect(get("[data-chart] svg")).toHaveCount(7);
  await open("ai");
  await get("#work button").first().click();
  await expect
    .poll(() => page.evaluate(() => window.testCopy))
    .toContain("Neko UI");
  for (const width of [1280, 768, 375, 320]) {
    await page.setViewportSize({ width, height: 850 });
    for (const name of Object.keys(samples)) {
      await open(name);
      const overflow = await page.evaluate(() =>
        [document.documentElement, document.querySelector("#work")].some(
          (el) => el.scrollWidth > el.clientWidth + 1,
        ),
      );
      if (overflow) errors.push(name + " overflow @" + width);
      if (width === 375 && ["report", "browse", "interactions"].includes(name))
        await shot(name + "-mobile");
    }
  }
  await get("#menu").click();
  await get('nav a[href="#report"]').click();
  await expect(get(".hero")).toBeVisible();
  expect(errors).toEqual([]);
  console.log(
    "PASS · interactions + " +
      Object.keys(samples).length +
      " views × 4 widths · no unexpected requests or page errors",
  );
} finally {
  await browser.close();
}
