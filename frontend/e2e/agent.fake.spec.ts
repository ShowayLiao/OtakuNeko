import { expect, test, type Page } from "@playwright/test";
import {
  clearFakeAgentSessions,
  MODEL_CREDENTIAL,
  PROVIDER_KEY_STORAGE,
  SEEDED_CHAT_MODEL,
  seedChatModel,
} from "./support/seedChatModel";

const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";

test.beforeEach(async ({ page }) => {
  // Session title generation is a separate BYOK request. Keep fake-backend
  // browser runs fully offline even after successful Agent runs.
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Fake session" }),
    }),
  );
});

type ObservedRequest = {
  method: string;
  path: string;
  body: unknown;
  headers: Promise<Record<string, string>>;
};

function isTitleRequest(request: ObservedRequest) {
  return (
    request.method === "POST" &&
    /\/agent\/sessions\/[^/]+\/title$/.test(request.path)
  );
}

function mayCarryModelCredential(request: ObservedRequest) {
  return (
    request.method === "POST" &&
    (isTitleRequest(request) ||
      /\/agent\/sessions\/[^/]+\/runs$/.test(request.path) ||
      /\/runs\/[^/]+\/resume$/.test(request.path) ||
      /\/runs\/[^/]+\/questions\/[^/]+\/answer$/.test(request.path) ||
      /\/agent\/models\/check$/.test(request.path))
  );
}

type Box = { x: number; y: number; width: number; height: number };

/**
 * Measures an element only after its rendered geometry has settled.
 *
 * `boundingBox()` can otherwise sample entrance/layout transitions mid-flight
 * and produce a transient overlap that never exists in the resting layout, so
 * sample across animation frames until two consecutive samples agree.
 */
async function settledBoundingBox(page: Page, testId: string): Promise<Box> {
  const locator = page.getByTestId(testId);
  let previous = "null";
  let settled: Box | null = null;
  await expect
    .poll(
      async () => {
        await page.evaluate(
          () =>
            new Promise<void>((resolve) => {
              requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
            }),
        );
        const box = await locator.boundingBox();
        if (box !== null && JSON.stringify(box) === previous) {
          settled = box;
          return true;
        }
        previous = box === null ? "null" : JSON.stringify(box);
        return false;
      },
      { timeout: 5_000, message: `等待 ${testId} 布局稳定` },
    )
    .toBe(true);
  if (settled === null) {
    throw new Error(`${testId} geometry did not settle`);
  }
  return settled;
}

async function setupLocalOwner(page: Page) {
  const setup = await page.evaluate(async (secret) => {
    const result = await fetch("/api/v2/auth/setup", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Local-Setup-Secret": secret,
      },
      body: JSON.stringify({ display_name: "Fake Browser Owner" }),
    });
    return { status: result.status };
  }, LOCAL_SETUP_SECRET);
  if (setup.status !== 201) {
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
  const reset = await page.evaluate(async () => {
    const list = await fetch("/api/v2/agent/sessions?limit=50", {
      credentials: "same-origin",
    });
    if (!list.ok) return { status: list.status, failures: [] as number[] };
    const body = (await list.json()) as {
      items: Array<{ session_id: string }>;
    };
    const failures: number[] = [];
    for (const session of body.items) {
      const response = await fetch(
        `/api/v2/agent/sessions/${encodeURIComponent(session.session_id)}`,
        { method: "DELETE", credentials: "same-origin" },
      );
      if (response.status !== 204 && response.status !== 404) {
        failures.push(response.status);
      }
    }
    return { status: list.status, failures };
  });
  expect(reset).toEqual({ status: 200, failures: [] });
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

async function startAskUserRun(page: Page, prompt: string) {
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  await page.getByTestId("chat-composer").locator("textarea").fill(prompt);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByTestId("ask-user-card")).toBeVisible({
    timeout: 20_000,
  });
}

test("throttled chat shows Retry-After and retains the unsent draft", async ({ page }) => {
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  let attempts = 0;
  await page.route("**/api/v2/agent/sessions/*/runs", async (route) => {
    attempts++;
    await route.fulfill({
      status: 429,
      headers: { "Retry-After": "17" },
      json: { error: { code: "rate_limited" } },
    });
  });
  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill("保留这条消息");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "17 秒" })).toBeVisible();
  await expect(input).toHaveValue("保留这条消息");
  expect(attempts).toBe(1);
});

test("same-origin Fake Agent streams and reconciles a Run without a second POST", async ({
  page,
}) => {
  const requests: ObservedRequest[] = [];
  const pageErrors: string[] = [];
  const observedRunStatuses: string[] = [];
  let disconnectedFirstEventStream = false;
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    requests.push({
      method: request.method(),
      path: `${url.pathname}${url.search}`,
      body: request.postDataJSON() ?? null,
      headers: request.allHeaders(),
    });
  });
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (/\/agent\/sessions\/[^/]+\/runs\/[^/]+$/.test(url.pathname)) {
      void response
        .json()
        .then((body) => {
          if (typeof body.status === "string")
            observedRunStatuses.push(body.status);
        })
        .catch(() => undefined);
    }
  });
  await page.route(
    "**/api/v2/agent/sessions/*/runs/*/events**",
    async (route) => {
      if (disconnectedFirstEventStream) {
        await route.continue();
        return;
      }
      disconnectedFirstEventStream = true;
      await route.abort("failed");
    },
  );

  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "配置模型" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeDisabled();
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();

  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill("stream in controlled parts");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator('article[data-message-role="user"]')).toContainText(
    "stream in controlled parts",
  );
  await expect.poll(() => disconnectedFirstEventStream).toBe(true);
  const eventRequestCount = () =>
    requests.filter(
      (request) =>
        request.method === "GET" && request.path.includes("/events?after="),
    ).length;
  await expect
    .poll(eventRequestCount, {
      message: `expected GET-only event reconnect; statuses observed: ${observedRunStatuses.join(",")}`,
    })
    .toBe(2);
  const assistant = page.locator('article[data-message-role="assistant"]');
  await expect(assistant).toContainText("Fake browser");
  await expect(assistant).not.toContainText("Fake browser answer");
  await releaseStreamPart(page, 1);
  await expect(assistant).toContainText("Fake browser answer");
  await expect(assistant).not.toContainText("Fake browser answer.");
  await releaseStreamPart(page, 2);
  await expect(assistant).toContainText("Fake browser answer.", {
    timeout: 20_000,
  });
  const safeTranscript = await page.locator("body").innerText();
  expect(safeTranscript).not.toContain("REASONING_CANARY");
  expect(safeTranscript).not.toContain("SECRET_CANARY");
  expect(safeTranscript).not.toContain(MODEL_CREDENTIAL);
  expect(page.url()).not.toContain(MODEL_CREDENTIAL);
  // Persisting the provider key is the seeded design; page state must not
  // copy the credential into any other browser storage entry.
  const credentialStorageKeys = await page.evaluate((canary) => {
    const keys: string[] = [];
    for (let index = 0; index < localStorage.length; index += 1) {
      const key = localStorage.key(index);
      if (key && (localStorage.getItem(key) ?? "").includes(canary))
        keys.push(key);
    }
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const key = sessionStorage.key(index);
      if (key && (sessionStorage.getItem(key) ?? "").includes(canary)) {
        keys.push(`session:${key}`);
      }
    }
    return keys;
  }, MODEL_CREDENTIAL);
  expect(credentialStorageKeys).toEqual([PROVIDER_KEY_STORAGE]);
  expect(pageErrors).toEqual([]);

  const runPosts = requests.filter(
    (request) =>
      request.method === "POST" &&
      /\/agent\/sessions\/[^/]+\/runs$/.test(request.path),
  );
  expect(runPosts).toHaveLength(1);
  const runPost = runPosts[0];
  expect(runPost.body).toMatchObject({
    schema_version: "1.0",
    client_request_id: expect.any(String),
    input: { text: "stream in controlled parts" },
    model: SEEDED_CHAT_MODEL,
    permission_mode: "manual",
  });
  const runBody = runPost.body as Record<string, unknown>;
  // GENUI-V1 adds exactly one optional top-level field after capability
  // discovery confirms it; every other key must stay closed.
  expect(Object.keys(runBody).filter((key) => key !== "genui").sort()).toEqual([
    "client_request_id",
    "input",
    "model",
    "permission_mode",
    "reasoning",
    "schema_version",
  ]);
  if ("genui" in runBody) {
    expect(runBody.genui).toEqual({ spec_version: 3 });
    expect(
      requests.some(
        (request) =>
          request.method === "POST" &&
          request.path === "/api/v2/agent/models/capabilities",
      ),
    ).toBe(true);
  }
  const runHeaders = await runPost.headers;
  expect(runHeaders.authorization).toBeUndefined();
  expect(runHeaders["x-model-credential"]).toBe(MODEL_CREDENTIAL);
  expect(runHeaders.cookie).toContain("otakuneko_session=");
  expect(runHeaders["idempotency-key"]).toBe(
    (runPost.body as { client_request_id: string }).client_request_id,
  );
  expect(
    requests.some(
      (request) =>
        request.method === "GET" && request.path.includes("/events?after="),
    ),
  ).toBe(true);
  // Session title generation moved server-side; the browser only refreshes the
  // session list, so no browser-side title POST is expected here.
  const titlePosts = requests.filter(isTitleRequest);
  expect(titlePosts).toHaveLength(0);
  for (const request of requests.filter((request) => request !== runPost)) {
    expect((await request.headers)["x-model-credential"]).toBeUndefined();
  }

  await page.reload();
  await expect(page.locator('article[data-message-role="user"]')).toContainText(
    "stream in controlled parts",
  );
  await expect(
    page.locator('article[data-message-role="assistant"]'),
  ).toContainText("Fake browser answer.");
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  expect(
    requests.filter(
      (request) =>
        request.method === "POST" &&
        /\/agent\/sessions\/[^/]+\/runs$/.test(request.path),
    ),
  ).toHaveLength(1);
  expect(
    requests.some(
      (request) =>
        request.method === "GET" &&
        /\/agent\/sessions\/[^/]+\/runs\/[^/]+$/.test(request.path),
    ),
  ).toBe(true);
  expect(requests.some((request) => request.path.startsWith("/api/v1/"))).toBe(
    false,
  );
});

test("same-origin Fake Run can be cancelled with one versioned command", async ({
  page,
}) => {
  const requests: ObservedRequest[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    requests.push({
      method: request.method(),
      path: `${url.pathname}${url.search}`,
      body: request.postDataJSON() ?? null,
      headers: request.allHeaders(),
    });
  });

  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("please wait for cancel");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible({
    timeout: 10_000,
  });

  const runPosts = requests.filter(
    (request) =>
      request.method === "POST" &&
      /\/agent\/sessions\/[^/]+\/runs$/.test(request.path),
  );
  const cancelPosts = requests.filter(
    (request) =>
      request.method === "POST" && /\/runs\/[^/]+\/cancel$/.test(request.path),
  );
  expect(runPosts).toHaveLength(1);
  expect(cancelPosts).toHaveLength(1);
  expect(cancelPosts[0].body).toMatchObject({
    schema_version: "1.0",
    command_id: expect.any(String),
    expected_state_version: expect.any(Number),
  });
  const cancelHeaders = await cancelPosts[0].headers;
  expect(cancelHeaders.authorization).toBeUndefined();
  expect(cancelHeaders["x-model-credential"]).toBeUndefined();
  expect(cancelHeaders["idempotency-key"]).toBe(
    (cancelPosts[0].body as { command_id: string }).command_id,
  );
});

test("same-origin Fake approval uses versioned approval and resume commands", async ({
  page,
}) => {
  const requests: ObservedRequest[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    requests.push({
      method: request.method(),
      path: `${url.pathname}${url.search}`,
      body: request.postDataJSON() ?? null,
      headers: request.allHeaders(),
    });
  });
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("please request approval");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("region", { name: "待审批操作" })).toBeVisible({
    timeout: 10_000,
  });
  await page
    .getByRole("region", { name: "待审批操作" })
    .getByRole("button", { name: "允许本次操作" })
    .click();
  await expect(
    page.getByText("Synthetic write completed after approval."),
  ).toBeVisible({ timeout: 15_000 });

  const privateCanaries = [
    "REASONING_CANARY",
    "SECRET_CANARY",
    MODEL_CREDENTIAL,
  ];
  const transcript = await page.locator("body").innerText();
  for (const canary of privateCanaries)
    expect(transcript).not.toContain(canary);

  const runPosts = requests.filter(
    (request) =>
      request.method === "POST" &&
      /\/agent\/sessions\/[^/]+\/runs$/.test(request.path),
  );
  const approvalPosts = requests.filter(
    (request) =>
      request.method === "POST" &&
      /\/runs\/[^/]+\/approvals\/[^/]+$/.test(request.path),
  );
  const resumePosts = requests.filter(
    (request) =>
      request.method === "POST" && /\/runs\/[^/]+\/resume$/.test(request.path),
  );
  expect(runPosts).toHaveLength(1);
  expect(approvalPosts).toHaveLength(1);
  expect(resumePosts).toHaveLength(1);
  expect(approvalPosts[0].body).toMatchObject({
    schema_version: "1.0",
    command_id: expect.any(String),
    expected_state_version: expect.any(Number),
    decision: "approve",
  });
  expect(resumePosts[0].body).toMatchObject({
    schema_version: "1.0",
    command_id: expect.any(String),
    expected_state_version: expect.any(Number),
    model: SEEDED_CHAT_MODEL,
  });

  const sessionId = runPosts[0].path.match(
    /\/agent\/sessions\/([^/]+)\/runs$/,
  )?.[1];
  const runId = approvalPosts[0].path.match(
    /\/runs\/([^/]+)\/approvals\//,
  )?.[1];
  expect(sessionId).toBeDefined();
  expect(runId).toBeDefined();
  const traceResponse = await page.request.get(
    `/api/v2/__e2e_trace/${sessionId}/${runId}`,
  );
  const trace = await traceResponse.text();
  expect(traceResponse.status(), trace).toBe(200);
  for (const canary of privateCanaries) expect(trace).not.toContain(canary);

  for (const request of [approvalPosts[0], resumePosts[0]]) {
    const headers = await request.headers;
    expect(headers.authorization).toBeUndefined();
    expect(headers["x-model-credential"]).toBe(
      request === resumePosts[0] ? MODEL_CREDENTIAL : undefined,
    );
    expect(headers["idempotency-key"]).toBe(
      (request.body as { command_id: string }).command_id,
    );
  }
});

test("AskUser card restores a waiting question on refresh and resumes the stream after a choice", async ({
  page,
}) => {
  const requests: ObservedRequest[] = [];
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    requests.push({
      method: request.method(),
      path: `${url.pathname}${url.search}`,
      body: request.postDataJSON() ?? null,
      headers: request.allHeaders(),
    });
  });

  await startAskUserRun(page, "ask user choice");
  const card = page.getByTestId("ask-user-card");
  await expect(card).toContainText("请选择要使用的模型");
  await expect(
    page.getByTestId("chat-composer").locator("textarea"),
  ).toHaveAttribute("placeholder", "等待你回答上方问题...");
  await expect(card.getByText("快速模型", { exact: true })).toBeVisible();
  await expect(card.getByText("精确模型", { exact: true })).toBeVisible();

  await page.reload();
  await expect(page.getByTestId("ask-user-card")).toBeVisible({
    timeout: 20_000,
  });
  await expect(page.getByTestId("ask-user-card")).toContainText(
    "请选择要使用的模型",
  );

  const composerInput = page.getByTestId("chat-composer").locator("textarea");
  await composerInput.fill("保留的草稿");
  await page.getByText("精确模型", { exact: true }).click();
  await page.getByTestId("ask-user-submit").click();

  await expect(
    page.getByText("Fake browser answer after user input."),
  ).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("ask-user-card")).toHaveCount(0);
  await expect(composerInput).toHaveValue("保留的草稿");

  const answerPosts = requests.filter(
    (request) =>
      request.method === "POST" &&
      /\/questions\/[^/]+\/answer$/.test(request.path),
  );
  expect(answerPosts).toHaveLength(1);
  const answerPost = answerPosts[0];
  expect(answerPost.path).toMatch(
    /^\/api\/v2\/agent\/sessions\/[^/]+\/runs\/[^/]+\/questions\/[^/]+\/answer$/,
  );
  expect(answerPost.body).toMatchObject({
    schema_version: "1.0",
    command_id: expect.any(String),
    expected_state_version: expect.any(Number),
    answers: [
      {
        question_id: expect.any(String),
        kind: "choice",
        option_id: expect.any(String),
      },
    ],
    model: SEEDED_CHAT_MODEL,
  });
  const answerHeaders = await answerPost.headers;
  expect(answerHeaders.authorization).toBeUndefined();
  expect(answerHeaders["x-model-credential"]).toBe(MODEL_CREDENTIAL);
  expect(answerHeaders["idempotency-key"]).toBe(
    (answerPost.body as { command_id: string }).command_id,
  );
  for (const request of requests.filter(
    (request) => request !== answerPost && !mayCarryModelCredential(request),
  )) {
    expect((await request.headers)["x-model-credential"]).toBeUndefined();
  }
  expect(pageErrors).toEqual([]);
});

test("AskUser card submits a text answer and resumes the stream", async ({
  page,
}) => {
  const requests: ObservedRequest[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    requests.push({
      method: request.method(),
      path: `${url.pathname}${url.search}`,
      body: request.postDataJSON() ?? null,
      headers: request.allHeaders(),
    });
  });

  await startAskUserRun(page, "ask user text");
  const card = page.getByTestId("ask-user-card");
  await expect(card).toContainText("请输入作品名称");
  const answerInput = card.getByRole("textbox", { name: "回答内容" });
  await expect(answerInput).toBeVisible();
  await answerInput.fill("  千与千寻  ");
  await page.getByTestId("ask-user-submit").click();

  await expect(
    page.getByText("Fake browser answer after user input."),
  ).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("ask-user-card")).toHaveCount(0);

  const answerPosts = requests.filter(
    (request) =>
      request.method === "POST" &&
      /\/questions\/[^/]+\/answer$/.test(request.path),
  );
  expect(answerPosts).toHaveLength(1);
  expect(answerPosts[0].body).toMatchObject({
    schema_version: "1.0",
    command_id: expect.any(String),
    expected_state_version: expect.any(Number),
    answers: [
      {
        question_id: expect.any(String),
        kind: "text",
        text: "千与千寻",
      },
    ],
    model: SEEDED_CHAT_MODEL,
  });
  const answerHeaders = await answerPosts[0].headers;
  expect(answerHeaders["x-model-credential"]).toBe(MODEL_CREDENTIAL);
  expect(answerHeaders["idempotency-key"]).toBe(
    (answerPosts[0].body as { command_id: string }).command_id,
  );
});

test("AskUser card aligns with the composer at 1440 and 390 and can be cancelled", async ({
  page,
}) => {
  const requests: ObservedRequest[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    requests.push({
      method: request.method(),
      path: `${url.pathname}${url.search}`,
      body: request.postDataJSON() ?? null,
      headers: request.allHeaders(),
    });
  });

  await startAskUserRun(page, "ask user choice");
  const card = page.getByTestId("ask-user-card");
  const composer = page.getByTestId("composer-card");
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(viewport);
    await expect(card).toBeVisible();
    // Measured only once the entrance/layout animation has settled: sampling
    // mid-flight used to report a phantom overlap with the composer.
    const cardBox = await settledBoundingBox(page, "ask-user-card");
    const composerBox = await settledBoundingBox(page, "composer-card");
    expect(Math.abs(cardBox.x - composerBox.x)).toBeLessThanOrEqual(1);
    expect(
      Math.abs(cardBox.x + cardBox.width - (composerBox.x + composerBox.width)),
    ).toBeLessThanOrEqual(1);
    if (process.env.E2E_ASKUSER_LAYOUT_DUMP === "1" && viewport.width === 1440) {
      const layout = await page.evaluate(() => {
        const card = document.querySelector('[data-testid="ask-user-card"]');
        const composer = document.querySelector('[data-testid="composer-card"]');
        const rectOf = (element: Element | null) =>
          element ? element.getBoundingClientRect().toJSON() : null;
        const styleOf = (element: Element | null) => {
          if (!element) return null;
          const style = getComputedStyle(element);
          return {
            position: style.position,
            top: style.top,
            bottom: style.bottom,
            maxHeight: style.maxHeight,
            overflowY: style.overflowY,
            marginBottom: style.marginBottom,
            transform: style.transform,
          };
        };
        const scrollParent = (element: Element | null) => {
          let node = element?.parentElement ?? null;
          while (node) {
            const style = getComputedStyle(node);
            if (
              /(auto|scroll)/.test(style.overflowY) &&
              node.scrollHeight > node.clientHeight + 1
            ) {
              return {
                tag: node.tagName,
                testId: node.getAttribute("data-testid"),
                scrollTop: node.scrollTop,
                scrollHeight: node.scrollHeight,
                clientHeight: node.clientHeight,
              };
            }
            node = node.parentElement;
          }
          return null;
        };
        const documentScroller = document.scrollingElement as HTMLElement | null;
        return {
          viewport: { width: innerWidth, height: innerHeight },
          card: rectOf(card),
          cardStyle: styleOf(card),
          composer: rectOf(composer),
          composerStyle: styleOf(composer),
          scrollParent: scrollParent(card),
          document: {
            scrollTop: documentScroller?.scrollTop ?? null,
            scrollHeight: documentScroller?.scrollHeight ?? null,
            clientHeight: documentScroller?.clientHeight ?? null,
            bodyScrollHeight: document.body.scrollHeight,
          },
          visualViewportHeight: visualViewport?.height ?? null,
        };
      });
      const { mkdirSync, writeFileSync } = await import("node:fs");
      const path = await import("node:path");
      const screens = path.resolve(__dirname, "../.artifacts/review-genui-v2/screens");
      mkdirSync(screens, { recursive: true });
      writeFileSync(
        path.resolve(screens, "triage-askuser-overlap.json"),
        JSON.stringify({ viewport, layout }, null, 2),
      );
      await page.screenshot({
        path: path.resolve(screens, "triage-askuser-overlap.png"),
        fullPage: false,
      });
    }
    expect(cardBox.y + cardBox.height).toBeLessThanOrEqual(composerBox.y);
  }

  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByTestId("ask-user-card")).toHaveCount(0, {
    timeout: 10_000,
  });
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible({
    timeout: 10_000,
  });
  const cancelPosts = requests.filter(
    (request) =>
      request.method === "POST" && /\/runs\/[^/]+\/cancel$/.test(request.path),
  );
  expect(cancelPosts).toHaveLength(1);
  expect(cancelPosts[0].body).toMatchObject({
    schema_version: "1.0",
    command_id: expect.any(String),
    expected_state_version: expect.any(Number),
  });
  const cancelHeaders = await cancelPosts[0].headers;
  expect(cancelHeaders.authorization).toBeUndefined();
  expect(cancelHeaders["x-model-credential"]).toBeUndefined();
  expect(cancelHeaders["idempotency-key"]).toBe(
    (cancelPosts[0].body as { command_id: string }).command_id,
  );
});
