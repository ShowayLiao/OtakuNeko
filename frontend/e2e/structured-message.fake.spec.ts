import { expect, test, type Page } from "@playwright/test";
import {
  clearFakeAgentSessions,
  seedChatModel,
} from "./support/seedChatModel";

/**
 * Structured message closed loop against the real backend + scripted fake model
 * (`fake-backend` project). The fake server enriches transcript `display`
 * snapshots deterministically because its composition has no media catalog.
 */

const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";

type TranscriptEntry = {
  entry_id: string;
  run_id: string;
  role: "user" | "assistant";
  content: string;
  turn_id: string;
  attempt_no: number;
  source_version?: string | null;
  references?: Array<{
    id: string;
    type: string;
    target: Record<string, unknown>;
    annotation?: string;
  }>;
  display?: Array<{
    reference_id: string;
    type: string;
    available: boolean;
    title?: string | null;
    subtitle?: string | null;
  }>;
};

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Structured session" }),
    }),
  );
});

test.setTimeout(90_000);

async function setupLocalOwner(page: Page) {
  const setup = await page.evaluate(async (secret) => {
    const result = await fetch("/api/v2/auth/setup", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Local-Setup-Secret": secret,
      },
      body: JSON.stringify({ display_name: "Structured Browser Owner" }),
    });
    return result.status;
  }, LOCAL_SETUP_SECRET);
  if (setup !== 201) {
    const localSession = await page.evaluate(async () => {
      const result = await fetch("/api/v2/auth/sessions/local", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      return result.status;
    });
    expect(localSession).toBe(200);
  }
  await page.evaluate(() =>
    window.dispatchEvent(new Event("agent:identity-changed")),
  );
}

async function releaseStreamPart(page: Page, part: number) {
  const response = await page.request.post(
    `http://127.0.0.1:8100/__e2e_stream_release/${part}`,
  );
  expect(response.ok()).toBe(true);
}

async function sendPrompt(page: Page, prompt: string) {
  await page.getByTestId("chat-composer").locator("textarea").fill(prompt);
  await page.getByRole("button", { name: "Send" }).click();
}

function selectMessageText(
  page: Page,
  entryId: string,
  start: number,
  end: number,
) {
  return page.evaluate(
    ({ entryId: id, start: from, end: to }) => {
      const article = document.querySelector(`article[data-entry-id="${id}"]`);
      const container = article?.querySelector("[data-message-content]");
      if (!container) throw new Error("message content missing");
      const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
      const node = walker.nextNode();
      if (!node) throw new Error("message text node missing");
      const range = document.createRange();
      range.setStart(node, from);
      range.setEnd(node, to);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      const rect = range.getBoundingClientRect();
      container.dispatchEvent(
        new MouseEvent("mouseup", {
          bubbles: true,
          clientX: rect.left + rect.width / 2,
          clientY: rect.top,
        }),
      );
    },
    { entryId, start, end },
  );
}

async function readTranscript(page: Page): Promise<TranscriptEntry[]> {
  return page.evaluate(async () => {
    const sessions = await fetch("/api/v2/agent/sessions?limit=5", {
      credentials: "same-origin",
    });
    const body = (await sessions.json()) as {
      items: Array<{ session_id: string }>;
    };
    const sessionId = body.items[0]?.session_id;
    if (!sessionId) return [];
    const response = await fetch(
      `/api/v2/agent/sessions/${encodeURIComponent(sessionId)}/transcript?limit=100`,
      { credentials: "same-origin" },
    );
    const transcript = (await response.json()) as {
      entries: TranscriptEntry[];
    };
    return transcript.entries;
  });
}

test("selection quote persists as a structured reference and restores read-only in history", async ({
  page,
}) => {
  const runBodies: Array<Record<string, unknown>> = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /\/agent\/sessions\/[^/]+\/runs$/.test(new URL(request.url()).pathname)
    ) {
      runBodies.push(request.postDataJSON() as Record<string, unknown>);
    }
  });

  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();

  await sendPrompt(page, "stream in controlled parts");
  await releaseStreamPart(page, 1);
  await releaseStreamPart(page, 2);
  const assistant = page.locator('article[data-message-role="assistant"]');
  await expect(assistant).toContainText("Fake browser answer.", {
    timeout: 30_000,
  });
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();

  const settled = await readTranscript(page);
  const assistantEntry = settled.find((entry) => entry.role === "assistant");
  const sourceEntry = settled.find((entry) => entry.role === "user");
  expect(assistantEntry?.entry_id).toBeTruthy();
  expect(assistantEntry?.source_version).toBeTruthy();
  expect(sourceEntry?.content).toBe("stream in controlled parts");

  // Quote the first word of the persisted assistant answer.
  await selectMessageText(page, assistantEntry!.entry_id, 0, 4);
  const menu = page.getByRole("menu", { name: "选中文字操作" });
  await expect(menu).toBeVisible();
  await menu.getByRole("menuitem", { name: "引用" }).click();

  const composer = page.getByTestId("chat-composer");
  await expect(
    composer
      .getByTestId("reference-chip-list")
      .getByRole("button", { name: "引用：Fake", exact: true }),
  ).toBeVisible();
  // Adding a quote auto-expands its editable detail card, so no extra click.
  await expect(composer.getByTestId("reference-detail")).toBeVisible();
  await expect(
    composer.getByRole("textbox", { name: "消息内容" }),
  ).toHaveValue("");
  await composer.getByRole("textbox", { name: "引用评论" }).fill("有意思的说法");
  await page.getByRole("button", { name: "Send" }).click();

  await expect.poll(() => runBodies.length).toBe(2);
  const structuredBody = runBodies[1] as {
    input: {
      text: string;
      references: Array<{
        type: string;
        target: Record<string, unknown>;
        annotation?: string;
      }>;
    };
  };
  expect(structuredBody.input.text).toBe("");
  expect(structuredBody.input.references).toHaveLength(1);
  expect(structuredBody.input.references[0]).toMatchObject({
    type: "quote",
    target: {
      message_id: assistantEntry!.entry_id,
      revision_id: assistantEntry!.source_version,
      selected_text: "Fake",
      range: { start: 0, end: 4 },
    },
    annotation: "有意思的说法",
  });
  await expect(assistant).toHaveCount(2, { timeout: 30_000 });

  // Durable transcript keeps the canonical references plus the server display
  // snapshot synthesized by the fake server.
  const persisted = await readTranscript(page);
  const persistedUser = persisted.find(
    (entry) => entry.role === "user" && (entry.references?.length ?? 0) > 0,
  );
  expect(persistedUser).toBeDefined();
  expect(persistedUser?.content).toBe("");
  expect(persistedUser?.references?.[0]).toMatchObject({
    type: "quote",
    annotation: "有意思的说法",
    target: {
      message_id: assistantEntry!.entry_id,
      revision_id: assistantEntry!.source_version,
      selected_text: "Fake",
      range: { start: 0, end: 4 },
    },
  });
  // The fake composition now wires the real SessionReferenceResolver, so the
  // display snapshot is server-owned: the resolver's stable quote title plus
  // the collapsed excerpt as subtitle. The client rebuilds the card title from
  // the canonical target, so only the snapshot shape is asserted here.
  expect(persistedUser?.display?.[0]).toMatchObject({
    type: "quote",
    available: true,
    title: "Quoted chat message",
    subtitle: "Fake",
  });

  // Reload: the restored history renders the shared, read-only card component.
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  const historyUser = page.locator('article[data-message-role="user"]').last();
  const historyChips = historyUser.getByTestId("reference-chip-list");
  await expect(historyChips).toBeVisible({ timeout: 30_000 });
  await expect(
    historyChips.getByRole("button", { name: "引用：Fake", exact: true }),
  ).toBeVisible();
  await expect(historyUser).not.toContainText("参考媒体：");
  await historyChips
    .getByRole("button", { name: "引用：Fake", exact: true })
    .click();
  const detail = page.getByTestId("reference-detail");
  await expect(detail).toBeVisible();
  await expect(detail).toContainText("Fake");
  await expect(page.getByRole("textbox", { name: "引用评论" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /移除引用/ })).toHaveCount(0);
});
