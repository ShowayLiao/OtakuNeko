import { expect, test, type Page, type Route } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { seedChatModel } from "./support/seedChatModel";

/**
 * TEMPORARY browser QA spec for the structured-message composer/history
 * reference UI repair (task-2). Phase controlled by QA_PHASE=before|after.
 *
 * It is HTTP-mocked (same shape as structured-message.mock.spec.ts) and adds
 * composer references through the app's own bridge events, so no media pages
 * have to be faked. Screenshots + computed-style audit are written under
 * docs/frontend-qa/screenshots/<phase>/.
 */

const SESSION_ID = "session-mock-refqa";
const PHASE = process.env.QA_PHASE === "after" ? "after" : "before";
const OUT_DIR = resolve(process.cwd(), "../docs/frontend-qa/screenshots", PHASE);

const COVER_PATH = "__qa__/cover.png";
// 1x1 PNG (red); enough to prove the cover <img> actually loads.
const COVER_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

type TranscriptEntry = {
  entry_id: string;
  run_id: string;
  turn_id: string;
  attempt_no: number;
  role: "user" | "assistant";
  content: string;
  source_version: string | null;
  references?: unknown[];
  display?: unknown[];
};

type MockState = {
  runPosts: Array<{ body: unknown; idempotencyKey: string | undefined }>;
  unexpectedApiRequests: string[];
  consoleErrors: string[];
  pageErrors: string[];
  failedRequests: string[];
};

const mediaTarget = { kind: "local", media_id: "42" };
const quoteTarget = {
  message_id: "entry-user-1",
  revision_id: "rev-1",
  selected_text: "第二句",
  range: { start: 4, end: 7 },
};

/** History row: display snapshot has media+quote, submitted refs carry annotations. */
const historyReferences = [
  {
    id: "hist-media-1",
    type: "media",
    target: mediaTarget,
    annotation: "开场画面很震撼",
  },
  {
    id: "hist-quote-1",
    type: "quote",
    target: {
      message_id: "entry-user-1",
      revision_id: "rev-1",
      selected_text: "第一句",
      range: { start: 0, end: 3 },
    },
    annotation: "这句台词很经典",
  },
];
const historyDisplay = [
  {
    reference_id: "hist-media-1",
    type: "media",
    available: true,
    title: "千与千寻",
    subtitle: "2001 · 剧场版",
    cover_url: "/__qa__/cover.png",
  },
  {
    reference_id: "hist-quote-1",
    type: "quote",
    available: true,
    title: "引用「第一句」",
    subtitle: "引用消息",
  },
];

const SEEDED_TRANSCRIPT: TranscriptEntry[] = [
  {
    entry_id: "entry-user-1",
    run_id: "run-1",
    turn_id: "run-1",
    attempt_no: 1,
    role: "user",
    content: "第一句。第二句！",
    source_version: "rev-1",
    references: [historyReferences[1]],
    display: [historyDisplay[1]],
  },
  {
    entry_id: "entry-assistant-1",
    run_id: "run-1",
    turn_id: "run-1",
    attempt_no: 1,
    role: "assistant",
    content: "已收到引用。",
    source_version: "rev-1",
  },
  {
    entry_id: "entry-user-h",
    run_id: "run-h",
    turn_id: "run-h",
    attempt_no: 1,
    role: "user",
    content: "这几条都很有代表性。",
    source_version: "rev-h",
    references: historyReferences,
    display: historyDisplay,
  },
  {
    entry_id: "entry-assistant-h",
    run_id: "run-h",
    turn_id: "run-h",
    attempt_no: 1,
    role: "assistant",
    content: "已收到结构化引用。",
    source_version: "rev-h",
  },
];

const diagnosticsByPage = new WeakMap<Page, MockState>();

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: "application/json",
    headers: { "cache-control": "no-store" },
    body: JSON.stringify(body),
  });
}

async function bootUi(page: Page, theme: "light" | "dark") {
  mkdirSync(OUT_DIR, { recursive: true });
  const state: MockState = {
    runPosts: [],
    unexpectedApiRequests: [],
    consoleErrors: [],
    pageErrors: [],
    failedRequests: [],
  };
  diagnosticsByPage.set(page, state);
  page.on("pageerror", (error) => state.pageErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") state.consoleErrors.push(message.text());
  });
  page.on("requestfailed", (request) =>
    state.failedRequests.push(
      `${request.method()} ${request.url()} :: ${request.failure()?.errorText ?? "unknown"}`,
    ),
  );

  await page.addInitScript(
    ({
      sessionId,
      appearance,
      coverPath,
    }: {
      sessionId: string;
      appearance: string;
      coverPath: string;
    }) => {
      window.sessionStorage.setItem("otakuneko:chat:active-session", sessionId);
      window.localStorage.setItem("APP_THEME_APPEARANCE", appearance);
      window.localStorage.setItem("APP_PRIMARY_COLOR", "#0072F5");
      // Stash the QA cover URL so the browser console never needs it.
      (window as unknown as { __QA_COVER_PATH__?: string }).__QA_COVER_PATH__ =
        coverPath;
    },
    { sessionId: SESSION_ID, appearance: theme, coverPath: COVER_PATH },
  );
  await seedChatModel(page);

  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();

    if (method === "GET" && path === "/api/v2/auth/bootstrap") {
      await json(route, { mode: "local_single_user", owner_initialized: true });
      return;
    }
    if (method === "GET" && ["/api/v2/library/items", "/api/v2/plans"].includes(path)) {
      await json(route, { items: [], next_cursor: null });
      return;
    }
    if (method === "GET" && path === "/api/v2/me") {
      await json(route, {
        user_id: "owner-1",
        tenant_id: "local",
        display_name: "Owner",
        status: "active",
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/library/items") {
      await json(route, { items: [], next_cursor: null });
      return;
    }
    if (method === "GET" && path === "/api/v2/settings") {
      await json(route, {
        settings: { onboarding: { dismissed: true }, theme: "system" },
        revisions: { theme: 1 },
      });
      return;
    }
    if (method === "POST" && path === "/api/v2/agent/models/capabilities") {
      await json(route, {
        schema_version: "1.0",
        reasoning: { supported: false, selections: ["auto"], default: "auto" },
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/sessions") {
      await json(route, {
        schema_version: "1.0",
        items: [{ session_id: SESSION_ID, created_at: null }],
        next_cursor: null,
      });
      return;
    }
    if (
      method === "GET" &&
      path === `/api/v2/agent/sessions/${SESSION_ID}/transcript`
    ) {
      await json(route, {
        schema_version: "1.0",
        entries: SEEDED_TRANSCRIPT,
        next_cursor: null,
      });
      return;
    }

    const runCollection = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs$/,
    );
    if (method === "POST" && runCollection) {
      const body = request.postDataJSON() as {
        input: {
          text: string;
          references?: Array<{ id: string; type: string; target: unknown }>;
        };
      };
      state.runPosts.push({
        body,
        idempotencyKey: request.headers()["idempotency-key"],
      });
      await json(
        route,
        {
          schema_version: "1.0",
          session_id: SESSION_ID,
          run_id: `run-mock-${state.runPosts.length}`,
          status: "running",
          state_version: 1,
          last_durable_sequence: 1,
        },
        202,
      );
      return;
    }

    const runPath = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs\/([^/]+)(?:\/(events|cancel))?$/,
    );
    if (runPath && method === "GET" && runPath[3] === "events") {
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "cache-control": "no-store" },
        body: "",
      });
      return;
    }
    if (runPath && method === "GET" && !runPath[3]) {
      await json(route, {
        schema_version: "1.0",
        run_id: runPath[2],
        status: "succeeded",
        state_version: 3,
        last_durable_sequence: 1,
      });
      return;
    }

    state.unexpectedApiRequests.push(`${method} ${path}`);
    await route.abort();
  });

  const appOrigin = new URL(test.info().project.use.baseURL!).origin;
  await page.route(
    (url) => url.protocol === "https:" && url.origin !== appOrigin,
    (route) => route.fulfill({ status: 200, body: "" }),
  );
  // Registered last so it wins over the blanket external route above.
  await page.route(`**/${COVER_PATH}`, (route) =>
    route.fulfill({
      status: 200,
      contentType: "image/png",
      headers: { "cache-control": "no-store" },
      body: COVER_PNG,
    }),
  );

  await page.goto("/", { timeout: 120_000 });
  await page.addStyleTag({
    content: "nextjs-portal { pointer-events: none !important; }",
  });
  await expect(page.getByTestId("chat-composer")).toBeVisible({
    timeout: 90_000,
  });
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled({
    timeout: 60_000,
  });
  await expect(page.locator('article[data-message-role="user"]')).toHaveCount(
    2,
    { timeout: 60_000 },
  );
  return state;
}

const CHIP = '[data-testid="reference-chip-list"] li[data-reference-id]';

async function injectComposerReferences(page: Page) {
  const appOrigin = new URL(page.url()).origin;
  await page.evaluate(
    ({ coverUrl, media, quote }) => {
      window.dispatchEvent(
        new CustomEvent("otakuneko:chat:media-reference", {
          detail: { ...media, cover: coverUrl },
        }),
      );
      window.dispatchEvent(
        new CustomEvent("otakuneko:chat:composer-reference", { detail: quote }),
      );
    },
    {
      coverUrl: `${appOrigin}/${COVER_PATH}`,
      media: {
        id: "ref-media-1",
        title: "千与千寻",
        cover: `${appOrigin}/${COVER_PATH}`,
        score: 9.3,
        tags: ["奇幻"],
        hasCollection: true,
        source: "media-library",
        sourceId: "42",
      },
      quote: {
        id: "ref-quote-1",
        type: "quote",
        target: quoteTarget,
        title: "第二句",
        subtitle: "引用消息",
      },
    },
  );
  const composer = page.getByTestId("chat-composer");
  await expect(composer.locator(CHIP)).toHaveCount(2, { timeout: 15_000 });
}

async function clearComposerReferences(page: Page) {
  const composer = page.getByTestId("chat-composer");
  const remove = composer.getByRole("button", { name: /^移除引用/ });
  const count = await remove.count();
  for (let index = count - 1; index >= 0; index -= 1) {
    await remove.nth(index).click();
  }
  await expect(composer.locator(CHIP)).toHaveCount(0, { timeout: 5_000 });
}

function shotPath(name: string): string {
  return resolve(OUT_DIR, `${name}.png`);
}

async function shotFull(page: Page, name: string) {
  await page.screenshot({ path: shotPath(name), fullPage: true });
  return shotPath(name);
}

async function shotComposer(page: Page, name: string) {
  const composer = page.getByTestId("chat-composer");
  await composer.scrollIntoViewIfNeeded();
  await composer.screenshot({ path: shotPath(name) });
  return shotPath(name);
}

type Checks = Array<{ name: string; pass: boolean; detail?: string }>;

async function runCheck(
  checks: Checks,
  name: string,
  fn: () => Promise<boolean | string>,
) {
  try {
    const result = await fn();
    if (typeof result === "string") {
      checks.push({ name, pass: true, detail: result });
    } else {
      checks.push({ name, pass: result });
    }
  } catch (error) {
    checks.push({
      name,
      pass: false,
      detail: error instanceof Error ? error.message : String(error),
    });
  }
}

async function collectAudit(page: Page, stage: string) {
  return page.evaluate((auditStage: string) => {
    const readTokens = (element: Element | null) => {
      if (!element) return null;
      const style = getComputedStyle(element);
      const names = [
        "--ant-color-primary",
        "--ant-color-primary-border",
        "--ant-color-primary-bg",
        "--ant-color-border",
        "--ant-color-border-secondary",
        "--ant-color-border-tertiary",
        "--ant-color-text-quaternary",
        "--ant-color-bg-container",
        "--ant-color-fill-tertiary",
        "--ant-color-fill-quaternary",
      ];
      const out: Record<string, string> = {};
      for (const name of names) {
        out[name] = style.getPropertyValue(name).trim();
      }
      return out;
    };
    const box = (element: Element | null) => {
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      return {
        width: Math.round(rect.width * 100) / 100,
        height: Math.round(rect.height * 100) / 100,
        top: Math.round(rect.top * 100) / 100,
      };
    };
    const styleOf = (element: Element | null, props: string[]) => {
      if (!element) return null;
      const style = getComputedStyle(element);
      const out: Record<string, string> = {};
      for (const prop of props) out[prop] = style.getPropertyValue(prop).trim();
      return out;
    };

    const composer = document.querySelector('[data-testid="composer-card"]');
    // Prefer the composer's chip list/detail; fall back to document order for
    // stages where the composer has neither (empty composer, history-only state).
    const chipList =
      composer?.querySelector('[data-testid="reference-chip-list"]') ??
      document.querySelector('[data-testid="reference-chip-list"]');
    const chip = chipList?.querySelector("li[data-reference-id]") ?? null;
    const chipButton = chip?.querySelector("button[aria-expanded]") ?? null;
    const chipTitle = chip?.querySelector("button span:nth-of-type(2)") ?? null;
    const detail =
      composer?.querySelector('[data-testid="reference-detail"]') ??
      document.querySelector('[data-testid="reference-detail"]');
    const detailHeader = detail?.querySelector("header") ?? null;
    const detailText =
      detail instanceof HTMLElement ? detail.innerText : null;
    const textarea = detail?.querySelector("textarea") ?? null;
    const quote =
      detail?.querySelector('[data-testid="reference-quote-text"]') ?? null;
    const comment =
      detail?.querySelector('[data-testid="reference-comment"]') ?? null;

    const detailChildren: Array<{
      tag: string;
      testid: string | null;
      fontSize: string;
      lineHeight: string;
      color: string;
      fontWeight: string;
      text: string;
    }> = [];
    if (detail) {
      for (const child of Array.from(detail.children)) {
        const style = getComputedStyle(child);
        detailChildren.push({
          tag: child.tagName.toLowerCase(),
          testid: child.getAttribute("data-testid"),
          fontSize: style.fontSize,
          lineHeight: style.lineHeight,
          color: style.color,
          fontWeight: style.fontWeight,
          text: (child as HTMLElement).innerText.slice(0, 120),
        });
      }
    }

    const detailBox = box(detail);
    const composerBox = box(composer);
    return {
      stage: auditStage,
      url: location.pathname,
      appearance: document.documentElement.getAttribute("data-appearance"),
      themePreference: localStorage.getItem("APP_THEME_APPEARANCE"),
      prefersDark: matchMedia("(prefers-color-scheme: dark)").matches,
      bodyBackground: getComputedStyle(document.body).backgroundColor,
      tokens: {
        documentElement: readTokens(document.documentElement),
        composerCard: readTokens(composer),
      },
      composerCard: {
        ...styleOf(composer, [
          "background-color",
          "border-top-width",
          "border-top-style",
          "border-top-color",
          "border-radius",
          "padding-top",
          "padding-right",
          "padding-bottom",
          "padding-left",
          "max-height",
          "min-height",
        ]),
        box: composerBox,
      },
      chips: {
        count: chipList?.querySelectorAll("li[data-reference-id]").length ?? 0,
        first: chip
          ? {
              type: chip.getAttribute("data-reference-type"),
              available: chip.getAttribute("data-reference-available"),
              ...styleOf(chip, [
                "height",
                "border-top-width",
                "border-top-color",
                "border-radius",
                "background-color",
              ]),
              buttonExpanded: chipButton?.getAttribute("aria-expanded"),
              titleFontSize: styleOf(chipTitle, [
                "font-size",
                "line-height",
                "max-width",
              ]),
              coverImgCount: chip.querySelectorAll("img").length,
              coverImgSrc:
                (chip.querySelector("img") as HTMLImageElement | null)?.src ??
                null,
              coverNaturalWidth:
                (chip.querySelector("img") as HTMLImageElement | null)
                  ?.naturalWidth ?? null,
              badges: chip.querySelectorAll("span").length,
              hasAnnotationIndicator: Boolean(
                chip.querySelector(
                  '[data-testid="reference-annotation-indicator"]',
                ),
              ),
            }
          : null,
        expandedButtonCount: document.querySelectorAll(
          '[data-testid="reference-chip-list"] button[aria-expanded="true"]',
        ).length,
      },
      detail: detail
        ? {
            ...styleOf(detail, [
              "background-color",
              "border-top-width",
              "border-top-style",
              "border-top-color",
              "border-radius",
              "padding-top",
              "padding-right",
              "padding-bottom",
              "padding-left",
              "gap",
            ]),
            box: detailBox,
            header: styleOf(detailHeader, [
              "font-size",
              "line-height",
              "color",
            ]),
            headerText:
              (detailHeader as HTMLElement | null)?.innerText ?? null,
            children: detailChildren,
            innerText: detailText,
            quote: styleOf(quote, [
              "font-size",
              "line-height",
              "color",
              "border-left-width",
              "border-left-color",
              "max-height",
            ]),
            comment: styleOf(comment, [
              "font-size",
              "line-height",
              "color",
            ]),
            textarea: textarea
              ? {
                  ...styleOf(textarea, [
                    "border-top-width",
                    "border-top-style",
                    "border-top-color",
                    "border-right-width",
                    "border-bottom-width",
                    "border-left-width",
                    "border-left-color",
                    "border-radius",
                    "outline-width",
                    "outline-style",
                    "outline-color",
                    "box-shadow",
                    "resize",
                    "height",
                    "font-size",
                    "line-height",
                    "background-color",
                    "padding-top",
                    "padding-left",
                  ]),
                  focused: document.activeElement === textarea,
                  offsetHeight: (textarea as HTMLElement).offsetHeight,
                  scrollHeight: textarea.scrollHeight,
                  clientHeight: textarea.clientHeight,
                  clientWidth: textarea.clientWidth,
                }
              : null,
          }
        : null,
      textPresence: {
        hasMediaLibraryLabel: /媒体库/.test(detailText ?? ""),
        hasSourceMediaHeader: /来源\s*·\s*媒体/.test(
          (detailHeader as HTMLElement | null)?.innerText ?? "",
        ),
        hasSourceMessageUuid: /来源消息|entry-user-1/.test(detailText ?? ""),
        hasUuidLike:
          /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i.test(
            detailText ?? "",
          ),
        detailLineCount: (detailText ?? "").split("\n").filter(Boolean).length,
        detailLines: (detailText ?? "").split("\n").slice(0, 12),
      },
      toolbar: (() => {
        const toolbar = document.querySelector(
          '[data-testid="composer-actions"]',
        );
        if (!toolbar) return null;
        const rect = toolbar.getBoundingClientRect();
        return {
          visible:
            getComputedStyle(toolbar).visibility !== "hidden" &&
            rect.height > 0,
          height: Math.round(rect.height * 100) / 100,
          bottomWithinViewport: rect.bottom <= window.innerHeight + 1,
        };
      })(),
      overflow: {
        viewportWidth: window.innerWidth,
        documentScrollWidth: document.documentElement.scrollWidth,
        horizontalOverflow:
          document.documentElement.scrollWidth > window.innerWidth + 1,
      },
      history: (() => {
        const article = document.querySelector(
          'article[data-entry-id="entry-user-h"]',
        );
        if (!article) return null;
        const historyChipList = article.querySelector(
          '[data-testid="reference-chip-list"]',
        );
        const historyDetail = article.querySelector(
          '[data-testid="reference-detail"]',
        );
        const historyText =
          historyDetail instanceof HTMLElement ? historyDetail.innerText : null;
        return {
          chipCount:
            historyChipList?.querySelectorAll("li[data-reference-id]").length ??
            0,
          detailOpen: Boolean(historyDetail),
          detailText: historyText,
          hasTextarea: Boolean(historyDetail?.querySelector("textarea")),
          hasComment: Boolean(
            historyDetail?.querySelector('[data-testid="reference-comment"]'),
          ),
          hasAnnotationText:
            /开场画面很震撼|这句台词很经典/.test(historyText ?? ""),
          hasViewSourceButton: Boolean(
            Array.from(historyDetail?.querySelectorAll("button") ?? []).some(
              (button) => button.textContent?.includes("查看来源"),
            ),
          ),
        };
      })(),
    };
  }, stage);
}

function saveAudit(name: string, data: unknown) {
  mkdirSync(OUT_DIR, { recursive: true });
  writeFileSync(
    resolve(OUT_DIR, `audit-${name}.json`),
    JSON.stringify(data, null, 2),
  );
}

function saveChecks(name: string, checks: Checks) {
  writeFileSync(
    resolve(OUT_DIR, `checks-${name}.json`),
    JSON.stringify(checks, null, 2),
  );
}

test.beforeAll(() => {
  mkdirSync(OUT_DIR, { recursive: true });
});

test("desktop light: baseline reference UI states + audit", async ({
  page,
}) => {
  test.setTimeout(300_000);
  const audit: Record<string, unknown> = { phase: PHASE, theme: "light" };
  const checks: Checks = [];
  const state = await bootUi(page, "light");
  const composer = page.getByTestId("chat-composer");

  // (1) empty composer
  await shotFull(page, "light-01-empty-composer-full");
  await shotComposer(page, "light-01-empty-composer-region");
  audit.emptyComposer = await collectAudit(page, "empty-composer");

  // (2) media + quote chips collapsed
  await injectComposerReferences(page);
  await shotFull(page, "light-02-collapsed-full");
  await shotComposer(page, "light-02-collapsed-region");
  const collapsedAudit = await collectAudit(page, "collapsed");
  audit.collapsed = collapsedAudit;
  saveAudit("light-desktop", audit);

  await runCheck(checks, "chip count = 2 collapsed", async () => {
    expect(await composer.locator(CHIP).count()).toBe(2);
    return `count=${await composer.locator(CHIP).count()}`;
  });
  await runCheck(checks, "media chip renders cover image", async () => {
    const cover = composer
      .locator(CHIP + '[data-reference-type="media"] img')
      .first();
    await expect(cover).toBeVisible({ timeout: 10_000 });
    const naturalWidth = await cover.evaluate(
      (element) => (element as HTMLImageElement).naturalWidth,
    );
    expect(naturalWidth).toBeGreaterThan(0);
    return `naturalWidth=${naturalWidth}`;
  });

  // (3) media chip detail expanded
  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await expect(composer.getByTestId("reference-detail")).toBeVisible({
    timeout: 10_000,
  });
  await shotFull(page, "light-03-media-detail-full");
  await shotComposer(page, "light-03-media-detail-region");
  const mediaAudit = await collectAudit(page, "media-detail");
  audit.mediaDetail = mediaAudit;
  saveAudit("light-desktop", audit);

  // (4) comment textarea focused
  const commentInput = composer.getByRole("textbox", { name: "引用评论" });
  await commentInput.click();
  await commentInput.fill("这段很重要\n第二行评论");
  await shotFull(page, "light-04-comment-focused-full");
  await shotComposer(page, "light-04-comment-focused-region");
  audit.commentFocused = await collectAudit(page, "comment-focused");
  saveAudit("light-desktop", audit);

  // comment Enter finishes editing (current composer contract), not send
  const runCountBeforeEnter = state.runPosts.length;
  await commentInput.press("Enter");
  await runCheck(checks, "comment Enter finishes editing without sending", async () => {
    await expect(composer.getByTestId("reference-detail")).toHaveCount(0, {
      timeout: 5_000,
    });
    expect(state.runPosts.length).toBe(runCountBeforeEnter);
    return "detail collapsed; runPosts unchanged";
  });

  // (5) quote chip detail expanded
  await composer.getByRole("button", { name: /^引用：第二句/ }).click();
  await expect(composer.getByTestId("reference-detail")).toContainText("第二句", {
    timeout: 10_000,
  });
  await shotFull(page, "light-05-quote-detail-full");
  await shotComposer(page, "light-05-quote-detail-region");
  audit.quoteDetail = await collectAudit(page, "quote-detail");
  saveAudit("light-desktop", audit);

  // interactions: collapse by clicking again, switch keeps annotation
  await composer.getByRole("button", { name: /^引用：第二句/ }).click();
  await runCheck(checks, "click expanded chip again collapses detail", async () => {
    await expect(composer.getByTestId("reference-detail")).toHaveCount(0, {
      timeout: 5_000,
    });
    return "detail count 0";
  });
  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await runCheck(checks, "switching chip keeps media annotation", async () => {
    const value = await composer
      .getByRole("textbox", { name: "引用评论" })
      .inputValue();
    expect(value).toContain("这段很重要");
    return JSON.stringify(value);
  });
  await composer.getByRole("button", { name: /^引用：第二句/ }).click();
  await runCheck(checks, "open another chip switches detail", async () => {
    await expect(composer.getByTestId("reference-detail")).toContainText(
      "第二句",
      { timeout: 5_000 },
    );
    return "quote detail shown";
  });

  // collapse composer detail so the history screenshots/audit are unambiguous
  await composer.getByRole("button", { name: /^引用：第二句/ }).click();
  await expect(composer.getByTestId("reference-detail")).toHaveCount(0, {
    timeout: 5_000,
  });

  // (6) history user message: collapsed then detail expanded
  const historyArticle = page.locator(
    'article[data-entry-id="entry-user-h"]',
  );
  await historyArticle.scrollIntoViewIfNeeded();
  await shotFull(page, "light-06-history-collapsed-full");
  await historyArticle.screenshot({
    path: shotPath("light-06-history-collapsed-region"),
  });
  audit.historyCollapsed = await collectAudit(page, "history-collapsed");
  await runCheck(checks, "history media chip renders cover image", async () => {
    const cover = historyArticle
      .locator(CHIP + '[data-reference-type="media"] img')
      .first();
    await expect(cover).toBeVisible({ timeout: 10_000 });
    const naturalWidth = await cover.evaluate(
      (element) => (element as HTMLImageElement).naturalWidth,
    );
    expect(naturalWidth).toBeGreaterThan(0);
    return `naturalWidth=${naturalWidth}`;
  });

  await historyArticle.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await expect(
    historyArticle.getByTestId("reference-detail"),
  ).toBeVisible({ timeout: 10_000 });
  await shotFull(page, "light-07-history-detail-full");
  await historyArticle.screenshot({
    path: shotPath("light-07-history-detail-region"),
  });
  audit.historyDetail = await collectAudit(page, "history-detail");
  saveAudit("light-desktop", audit);
  await runCheck(checks, "history detail is read-only (no textarea)", async () => {
    expect(
      await historyArticle.getByRole("textbox", { name: "引用评论" }).count(),
    ).toBe(0);
    return "no comment textarea";
  });
  await runCheck(checks, "history detail shows read-only comment", async () => {
    const count = await historyArticle
      .getByTestId("reference-comment")
      .count();
    return count > 0 ? `comment paragraphs=${count}` : "NO comment paragraph (baseline bug)";
  });

  // (6b) history quote detail: source label, submitted comment, no ids/controls
  await historyArticle
    .getByRole("button", { name: "引用：第一句", exact: true })
    .click();
  await expect(
    historyArticle.getByTestId("reference-detail"),
  ).toBeVisible({ timeout: 10_000 });
  await shotFull(page, "light-07b-history-quote-detail-full");
  await historyArticle.screenshot({
    path: shotPath("light-07b-history-quote-detail-region"),
  });
  await runCheck(
    checks,
    "history quote detail: source label, no internal ids, read-only",
    async () => {
      const detail = historyArticle.getByTestId("reference-detail");
      const text = (await detail.innerText()).trim();
      expect(text).toContain("引用自你的消息");
      expect(text).toContain("第一句");
      expect(text).toContain("这句台词很经典");
      expect(text).not.toMatch(/entry-user|来源消息|message_id|rev-/);
      expect(await detail.locator("textarea").count()).toBe(0);
      expect(
        await historyArticle.getByRole("button", { name: /^移除引用/ }).count(),
      ).toBe(0);
      return text.replace(/\s*\n+\s*/g, " | ");
    },
  );

  // (7) narrow 390px snapshots
  await clearComposerReferences(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(500);
  await injectComposerReferences(page);
  await shotFull(page, "narrow-390-07-collapsed-full");
  await shotComposer(page, "narrow-390-07-collapsed-region");
  audit.narrowCollapsed = await collectAudit(page, "narrow-collapsed");
  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await expect(composer.getByTestId("reference-detail")).toBeVisible({
    timeout: 10_000,
  });
  await shotFull(page, "narrow-390-07-media-detail-full");
  await shotComposer(page, "narrow-390-07-media-detail-region");
  audit.narrowMediaDetail = await collectAudit(page, "narrow-media-detail");
  saveAudit("light-desktop", audit);
  await runCheck(checks, "no horizontal overflow at 390px", async () => {
    const overflow = await page.evaluate(() => ({
      viewport: window.innerWidth,
      scroll: document.documentElement.scrollWidth,
    }));
    expect(overflow.scroll).toBeLessThanOrEqual(overflow.viewport + 1);
    return JSON.stringify(overflow);
  });
  await runCheck(checks, "toolbar visible at 390px", async () => {
    const toolbar = composer.getByTestId("composer-actions");
    await expect(toolbar).toBeVisible();
    const box = await toolbar.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.y + box!.height).toBeLessThanOrEqual(844 + 1);
    return `box=${JSON.stringify(box)}`;
  });

  // delete chip: must remove and not expand; collapsed refs still send
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(300);
  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await expect(composer.getByTestId("reference-detail")).toHaveCount(0, {
    timeout: 5_000,
  });
  await composer.getByRole("button", { name: /^移除引用：第二句/ }).click();
  await runCheck(checks, "delete removes chip without expanding detail", async () => {
    await expect(composer.locator(CHIP)).toHaveCount(1, { timeout: 5_000 });
    expect(await composer.getByTestId("reference-detail").count()).toBe(0);
    return "one chip left, no detail";
  });
  await clearComposerReferences(page);
  await injectComposerReferences(page);
  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await composer
    .getByRole("textbox", { name: "引用评论" })
    .fill("很喜欢这个画面");
  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await expect(composer.getByTestId("reference-detail")).toHaveCount(0);
  await page.getByRole("textbox", { name: "消息内容" }).fill("引用发送测试");
  await page.getByRole("button", { name: "Send" }).click();
  await runCheck(
    checks,
    "collapsed references + annotation reach Run POST",
    async () => {
      await expect.poll(() => state.runPosts.length, { timeout: 15_000 }).toBe(1);
      const body = state.runPosts[0].body as {
        input: {
          text: string;
          references: Array<{ type: string; annotation?: string }>;
        };
      };
      expect(body.input.text).toBe("引用发送测试");
      expect(body.input.references).toHaveLength(2);
      // The annotation was typed on the media chip, so assert it on whichever
      // reference carries it (previously this wrongly targeted the quote ref).
      const annotated = body.input.references.find(
        (reference) => reference.annotation === "很喜欢这个画面",
      );
      expect(annotated).toBeDefined();
      expect(annotated?.type).toBe("media");
      return JSON.stringify(body.input.references);
    },
  );
  await shotFull(page, "light-08-after-send-full");
  saveAudit("light-desktop", audit);
  saveChecks("light-desktop", checks);
  writeFileSync(
    resolve(OUT_DIR, "diagnostics-light-desktop.json"),
    JSON.stringify(
      {
        consoleErrors: state.consoleErrors,
        pageErrors: state.pageErrors,
        failedRequests: state.failedRequests,
        unexpectedApiRequests: state.unexpectedApiRequests,
      },
      null,
      2,
    ),
  );
});

test("desktop dark: baseline reference UI states + theme-token audit", async ({
  page,
}) => {
  test.setTimeout(300_000);
  const audit: Record<string, unknown> = { phase: PHASE, theme: "dark" };
  const state = await bootUi(page, "dark");
  const composer = page.getByTestId("chat-composer");

  await shotFull(page, "dark-09-empty-composer-full");
  await composer.scrollIntoViewIfNeeded();
  await composer.screenshot({ path: shotPath("dark-09-empty-composer-region") });
  audit.emptyComposer = await collectAudit(page, "empty-composer");

  await injectComposerReferences(page);
  await shotFull(page, "dark-10-collapsed-full");
  await shotComposer(page, "dark-10-collapsed-region");
  audit.collapsed = await collectAudit(page, "collapsed");

  await composer.getByRole("button", { name: "引用：千与千寻", exact: true }).click();
  await expect(composer.getByTestId("reference-detail")).toBeVisible({
    timeout: 10_000,
  });
  await shotFull(page, "dark-11-media-detail-full");
  await shotComposer(page, "dark-11-media-detail-region");
  audit.mediaDetail = await collectAudit(page, "media-detail");
  // dark quote detail: accent rule + quote/detail contrast in dark theme
  try {
    await composer
      .getByRole("button", { name: /^引用：第二句/ })
      .click();
    await expect(composer.getByTestId("reference-detail")).toContainText(
      "第二句",
      { timeout: 10_000 },
    );
    await shotFull(page, "dark-12-quote-detail-full");
    await shotComposer(page, "dark-12-quote-detail-region");
    audit.quoteDetail = await collectAudit(page, "quote-detail");
    audit.quoteDetailDark = await page.evaluate(() => {
      const quote = document.querySelector(
        '[data-testid="reference-quote-text"]',
      ) as HTMLElement | null;
      const detail = quote?.closest(
        '[data-testid="reference-detail"]',
      ) as HTMLElement | null;
      if (!quote || !detail) return null;
      const quoteStyle = getComputedStyle(quote);
      const detailStyle = getComputedStyle(detail);
      return {
        quoteBorderLeft: quoteStyle.borderLeftColor,
        quoteBorderLeftWidth: quoteStyle.borderLeftWidth,
        quoteColor: quoteStyle.color,
        quoteFontSize: `${quoteStyle.fontSize}/${quoteStyle.lineHeight}`,
        detailBackground: detailStyle.backgroundColor,
        detailRadius: detailStyle.borderRadius,
      };
    });
  } catch (error) {
    audit.quoteDetailDarkError = String(error);
  }
  saveAudit("dark-desktop", audit);
  writeFileSync(
    resolve(OUT_DIR, "diagnostics-dark-desktop.json"),
    JSON.stringify(
      {
        consoleErrors: state.consoleErrors,
        pageErrors: state.pageErrors,
        failedRequests: state.failedRequests,
        unexpectedApiRequests: state.unexpectedApiRequests,
      },
      null,
      2,
    ),
  );
});
