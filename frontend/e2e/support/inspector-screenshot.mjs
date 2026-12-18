// Local visual check for the fixture-mode run inspector (not part of e2e gates).
// Usage: node e2e/support/inspector-screenshot.mjs <baseUrl> <outDir>
import { mkdirSync } from "node:fs";
import { chromium } from "@playwright/test";

const base = process.argv[2] ?? "http://127.0.0.1:5199/run-inspector/";
const outDir = process.argv[3] ?? ".runtime/inspector-qa";
mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on("console", (message) => {
  if (message.type() === "error") console.log("[console.error]", message.text());
});
page.on("pageerror", (error) => console.log("[pageerror]", error.message));

await page.goto(`${base}?session_id=sess_demo&run_id=run_acceptance&view=graph`);
await page.getByTestId("round-container").first().waitFor({ timeout: 20000 });
await page.getByRole("button", { name: "Expand all" }).click();
await page.waitForTimeout(600);
await page.screenshot({ path: `${outDir}/graph-rounds.png`, fullPage: false });

const labels = await page
  .locator('[data-testid="round-label"]')
  .evaluateAll((nodes) => nodes.map((node) => node.textContent));
const statuses = await page
  .locator('[data-testid="round-status"]')
  .evaluateAll((nodes) => nodes.map((node) => node.textContent));
console.log("rounds:", JSON.stringify(labels));
console.log("statuses:", JSON.stringify(statuses));
const cards = await page
  .locator('[data-testid="round-card"]')
  .evaluateAll((nodes) =>
    nodes.map((node) => ({
      operationId: node.getAttribute("data-operation-id"),
      role: node.getAttribute("data-role"),
      text: node.textContent,
    })),
  );
console.log("cards:", JSON.stringify(cards, null, 1));

// Click the 46.1s tool card and capture the details panel.
const tool = page.locator('[data-operation-id="op:tool:inv_2"]').first();
if (await tool.count()) {
  await tool.evaluate((node) => node.click());
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${outDir}/graph-tool-selected.png` });
}

// Select the context operation and open the Context tab to inspect the facts.
const contextCard = page.locator('[data-operation-id="op:context:ctx_main"]').first();
if (await contextCard.count()) {
  await contextCard.evaluate((node) => node.click());
  await page.waitForTimeout(600);
  const contextTab = page.getByRole("tab", { name: "Context" });
  if (await contextTab.count()) {
    await contextTab.evaluate((node) => node.click());
    await page.waitForTimeout(400);
  }
  await page.screenshot({ path: `${outDir}/context-operation.png` });
  const detail = page.locator('[data-testid="operation-detail"]');
  if (await detail.count()) {
    const contextText = await detail.innerText();
    console.log("context detail:\n", contextText.slice(0, 1600));
  } else {
    console.log("detail text:", (await page.locator("aside.evidence-panel, .evidence-panel").innerText()).slice(0, 1600));
  }
}

await browser.close();
console.log("screenshots written to", outDir);
