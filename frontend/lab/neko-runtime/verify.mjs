import { chromium, expect } from "@playwright/test";
import { mkdir } from "node:fs/promises";
const base = "http://127.0.0.1:" + Number(process.argv[2] || 4373);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1380, height: 900 } });
page.setDefaultTimeout(3800);
const host = (s) => page.locator(s);
const preview = (s) => page.frameLocator("iframe").locator(s);
const errors = [],
  network = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.route("**/*", (route) => {
  const url = route.request().url();
  if (
    ![
      base + "/",
      ...["frame", "host.css", "examples.mjs", "host.mjs", "logo.svg"].map(
        (name) => base + "/" + name,
      ),
    ].includes(url)
  ) {
    network.push(url);
    return route.abort();
  }
  return route.continue();
});
await page.addInitScript(() =>
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async (text) => (window.testCopy = text) },
  }),
);
const state = (kind) =>
  expect(host("#status")).toHaveAttribute("data-kind", kind);
async function run(html, expected = "ready") {
  await host("#input").fill(html);
  await host("#run").click();
  await state(expected);
}
async function sample(key) {
  await host("#sample").selectOption(key);
  await state("ready");
}
const screenshot = (key) =>
  page.screenshot({ path: ".tmp/" + key + ".png", fullPage: true });
try {
  await mkdir(".tmp", { recursive: true });
  await page.goto(base);
  await state("ready");
  await expect(host("iframe")).toHaveAttribute("sandbox", "allow-scripts");
  await expect(preview("#total")).toHaveText("¥48");
  await screenshot("desktop");
  await preview("#plus").click();
  await preview("#seat").selectOption("72");
  await expect(preview("#total")).toHaveText("¥144");
  await preview("#buy").click();
  await expect(preview("#receipt")).toContainText("2 人");
  await host("#logButton").click();
  await expect(host("#logs")).toContainText("已生成 2 张示例车票");
  await host("#logButton").click();
  await host("#copy").click();
  expect(await page.evaluate(() => window.testCopy)).toContain("海风专列");
  await host("#theme").click();
  await state("ready");
  await expect(preview("html")).toHaveAttribute("data-appearance", "dark");
  await expect(preview("#total")).toHaveText("¥48");
  await host('[data-w="375px"]').click();
  await expect(host("iframe")).toHaveCSS("width", "375px");
  await host("#full").click();
  await expect(host(".viewer")).toHaveClass(/expanded/);
  await host("#full").click();
  await host("#theme").click();
  await state("ready");
  await sample("chart");
  await expect(preview("#chart rect")).toHaveCount(3);
  await preview("#change").click();
  await expect(preview("#chart polyline")).toHaveCount(1);
  await sample("canvas");
  await expect(preview("#preview")).not.toHaveClass(/neko/);
  const first = await preview("canvas").evaluate((c) => c.toDataURL());
  await expect
    .poll(() => preview("canvas").evaluate((c) => c.toDataURL()))
    .not.toBe(first);
  await host("#stop").click();
  await expect(host("iframe")).toHaveCount(0);
  await sample("blank");
  await host("#input").fill("<h1>自动更新</h1>");
  await expect(preview("h1")).toHaveText("自动更新");
  await host("#auto").uncheck();
  await host("#input").fill("<h1>暂停更新</h1>");
  await page.waitForTimeout(750);
  await expect(preview("h1")).toHaveText("自动更新");
  await host("#input").press("Control+Enter");
  await expect(preview("h1")).toHaveText("暂停更新");
  await run(
    `<button onclick="this.textContent='完成'">测试</button><script>document.addEventListener('DOMContentLoaded',()=>{const el=document.createElement('span');el.textContent='加载完成';document.body.appendChild(el)})</script>`,
  );
  await preview("button").click();
  await expect(preview("button")).toHaveText("完成");
  await expect(preview("span")).toHaveText("加载完成");
  await run(
    `<p id="v">0</p><script>let i=0;setInterval(()=>{document.querySelector('p').textContent=++i},50)</script>`,
  );
  await expect(preview("#v")).not.toHaveText("0");
  await host("#stop").click();
  await state("idle");
  await expect(host("iframe")).toHaveCount(0);
  await run(`<script>while(true){}</script>`, "error");
  await expect(host("#diagnostic")).toContainText("超时");
  await run(
    "<script>for(let i=0;i<65;i++)setInterval(()=>{},500)</script>",
    "error",
  );
  await expect(host("#diagnostic")).toContainText("计时器数量超限");
  await run('<input type="radio" name="choice" checked><input type="radio" name="choice">');
  await preview("input").last().click();
  await expect(preview("input").first()).not.toBeChecked();
  await expect(preview("input").last()).toBeChecked();
  await run(
    '<div data-list data-size="1"><div data-items>' +
      "<b>x</b>".repeat(2496) +
      "</div><nav data-pages></nav></div>",
    "error",
  );
  await expect(host("#diagnostic")).toContainText("节点总量超过");
  await run("<canvas></canvas>".repeat(9), "error");
  await expect(host("#diagnostic")).toContainText("画布数量超限");
  await run("<script>let = ;</script>", "error");
  await expect(host("#diagnostic")).toContainText("SyntaxError");
  await run(
    "<button>点击</button><script>document.querySelector('button').onclick=()=>{throw Error('示例异常')}</script>",
  );
  await preview("button").click();
  await state("error");
  await expect(host("#diagnostic")).toContainText("示例异常");
  await expect(host("#diagnostic")).toContainText("第 1 行");
  await run("x".repeat(131073), "error");
  await run(`<script src="/forbidden.js"></script>
   <meta http-equiv="refresh" content="0;url=/forbidden">
   <link rel="stylesheet" href="/forbidden.css"><style>body{background-image:url(/forbidden.png)}</style>
   <iframe src="/forbidden"></iframe><img src="/forbidden.jpg"><a href="/forbidden">链接</a>
   <p id="limits"></p>
   <script>document.getElementById('limits').textContent=[typeof parent,typeof fetch,typeof localStorage,typeof location,typeof WebSocket,typeof document.cookie,typeof navigator].join(',')</script>`);
  await expect(preview("#limits")).toHaveText(
    Array(7).fill("undefined").join(","),
  );
  await expect(
    preview(
      "#preview iframe,#preview [src],#preview [href],#preview script,#preview link",
    ),
  ).toHaveCount(0);
  await expect(host("#diagnostic")).toContainText("已忽略");
  await preview("#preview a").click();
  await sample("ticket");
  await sample("blank");
  await expect(preview("#limits")).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await host("#reset").click();
  await expect(preview("h1")).toContainText("你好");
  await sample("ticket");
  await host('[data-w="100%"]').click();
  for (const width of [1280, 768, 375, 320]) {
    await page.setViewportSize({ width, height: 860 });
    await expect(preview("#plus")).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    expect(
      await preview("body").evaluate(
        (el) => el.scrollWidth <= el.ownerDocument.documentElement.clientWidth,
      ),
    ).toBe(true);
    if (width === 375) await screenshot("mobile");
  }
  expect(errors).toEqual([]);
  expect(network).toEqual([]);
  console.log(
    "PASS · rendering, interaction, Canvas, updates, drafts, lifecycle, resource limits, isolation, blocked requests, 4 widths",
  );
} finally {
  await browser.close();
}
