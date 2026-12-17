import { expect, test, type Page } from "@playwright/test";
import {
  clearFakeAgentSessions,
  seedChatModel,
} from "./support/seedChatModel";

const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";
const PROMPT = "retry-once";
const LATEST_ANSWER = "Fake retry answer.";
const DISCARDED_ANSWER = "Discarded failed attempt answer.";

type TranscriptEntry = {
  entry_id: string;
  run_id: string;
  role: "user" | "assistant";
  content: string;
  turn_id: string;
  attempt_no: number;
  retry_of_run_id?: string | null;
};

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Retry session" }),
    }),
  );
});

async function setupLocalOwner(page: Page) {
  const setup = await page.evaluate(async (secret) => {
    const result = await fetch("/api/v2/auth/setup", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Local-Setup-Secret": secret,
      },
      body: JSON.stringify({ display_name: "Retry Browser Owner" }),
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
    const transcript = (await response.json()) as { entries: TranscriptEntry[] };
    return transcript.entries;
  });
}

test("retrying a failed attempt keeps one user message and shows only the latest attempt", async ({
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
  const userBubbles = page.locator("div.bg-\\[var\\(--chat-user-bubble\\)\\]");

  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();

  await page.getByTestId("chat-composer").locator("textarea").fill(PROMPT);
  await page.getByRole("button", { name: "Send" }).click();

  await expect(page.getByRole("button", { name: "重新尝试" })).toBeVisible({
    timeout: 30_000,
  });
  await expect(userBubbles).toHaveCount(1);
  await expect(page.getByText(DISCARDED_ANSWER)).toHaveCount(0);

  const failedTranscript = await readTranscript(page);
  const failedAttempt = failedTranscript.find((entry) => entry.role === "user");
  expect(failedAttempt).toBeDefined();
  expect(failedAttempt?.attempt_no).toBe(1);

  await page.getByRole("button", { name: "重新尝试" }).click();
  await expect(page.getByText(LATEST_ANSWER)).toBeVisible({ timeout: 30_000 });

  // The default chat stream keeps a single user message and a single answer.
  await expect(userBubbles).toHaveCount(1);
  await expect(page.locator(".chat-markdown")).toHaveCount(1);
  await expect(page.getByText(LATEST_ANSWER)).toHaveCount(1);
  await expect(page.getByText(DISCARDED_ANSWER)).toHaveCount(0);

  // The retry is a new Attempt of the same Turn, sent with retry_of_run_id.
  expect(runBodies).toHaveLength(2);
  expect(runBodies[1]).toMatchObject({
    retry_of_run_id: failedAttempt?.run_id,
  });

  const transcript = await readTranscript(page);
  const userEntries = transcript.filter((entry) => entry.role === "user");
  const assistantEntries = transcript.filter(
    (entry) => entry.role === "assistant",
  );
  expect(userEntries.map((entry) => entry.attempt_no)).toEqual([1, 2]);
  expect(userEntries[0].turn_id).toBe(userEntries[1].turn_id);
  expect(userEntries[1].retry_of_run_id).toBe(userEntries[0].run_id);
  expect(assistantEntries).toHaveLength(1);
  expect(assistantEntries[0].attempt_no).toBe(2);
  expect(assistantEntries[0].content).toBe(LATEST_ANSWER);

  // Reload keeps the same logical projection.
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(userBubbles).toHaveCount(1);
  await expect(page.getByText(LATEST_ANSWER)).toHaveCount(1);
  await expect(page.getByText(DISCARDED_ANSWER)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "重新尝试" })).toHaveCount(0);
});
