import { redactHeaders, redactString, redactValue, truncateString } from "./redaction.mjs";

const APPROVAL_LABEL_MAP = {
  manual: "手动审批",
  auto: "自动审批",
  full_access: "完全允许",
};

/**
 * Sleeps for the given milliseconds.
 * @param {number} ms
 */
export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Checks whether the current page URL is on the target chat root route.
 * @param {import("@playwright/test").Page} page
 * @param {string} baseUrl
 */
export async function ensureOnChatPage(page, baseUrl) {
  const targetOrigin = new URL(baseUrl).origin;
  const currentUrl = page.url();
  let needsGoto = !currentUrl || currentUrl === "about:blank";
  if (!needsGoto) {
    try {
      const parsed = new URL(currentUrl);
      needsGoto = parsed.origin !== targetOrigin || (parsed.pathname !== "/" && !parsed.pathname.startsWith("/?"));
    } catch {
      needsGoto = true;
    }
  }
  if (needsGoto) {
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  }
}

/**
 * Formats micro-CNY (1 CNY = 1,000,000 micro) into a readable balance string.
 * @param {number | null | undefined} micro
 * @param {number} [decimals]
 */
export function formatMicroCny(micro, decimals = 2) {
  if (typeof micro !== "number" || !Number.isFinite(micro)) return "¥?";
  const clamped = Math.max(0, micro);
  const value = clamped / 1_000_000;
  return `¥${value.toFixed(decimals)}`;
}

/**
 * Formats a per-turn or cumulative cost delta in CNY with 4 decimals so small charges stay visible.
 * @param {number | null | undefined} micro
 */
export function formatCostDeltaCny(micro) {
  if (typeof micro !== "number" || !Number.isFinite(micro)) return "未知";
  return formatMicroCny(micro, 4);
}

/**
 * Checks whether the browser currently has an authenticated session via /api/v2/me.
 * @param {import("@playwright/test").Page} page
 * @returns {Promise<boolean>}
 */
export async function isSessionAuthenticated(page) {
  try {
    return await page.evaluate(async () => {
      try {
        const resp = await fetch("/api/v2/me", { credentials: "same-origin", cache: "no-store" });
        return resp.ok;
      } catch {
        return false;
      }
    });
  } catch {
    return false;
  }
}

/**
 * Fetches the current user's Managed Trial quota status (best-effort, read-only).
 * Returns null when not on trial, unbound, or endpoint unavailable.
 * @param {import("@playwright/test").Page} page
 */
export async function fetchTrialQuota(page) {
  try {
    const res = await page.evaluate(async () => {
      try {
        const resp = await fetch("/api/v2/trial/status", { credentials: "same-origin", cache: "no-store" });
        if (!resp.ok) return null;
        return await resp.json();
      } catch {
        return null;
      }
    });
    if (!res || !res.bound) return null;
    return {
      available: true,
      bound: true,
      status: res.status ?? null,
      model_name: res.model_name ?? null,
      reasoning_policy: res.reasoning_policy ?? null,
      granted_micro: typeof res.granted_micro === "number" ? res.granted_micro : 0,
      spent_micro: typeof res.spent_micro === "number" ? res.spent_micro : 0,
      reserved_micro: typeof res.reserved_micro === "number" ? res.reserved_micro : 0,
      available_micro: typeof res.available_micro === "number" ? res.available_micro : 0,
    };
  } catch {
    return null;
  }
}

/**
 * Waits until the user is authenticated (/api/v2/me === 200), the chat composer is visible,
 * and the Send button is enabled.
 * Prints friendly Chinese guidance if the user needs to sign in or pick a model first.
 * @param {import("@playwright/test").Page} page
 * @param {{ timeoutMs?: number, log?: (msg: string) => void }} [options]
 */
export async function waitForChatReady(page, options = {}) {
  const timeoutMs = options.timeoutMs ?? 300_000;
  const log = options.log ?? (() => {});
  const start = Date.now();
  const deadline = start + timeoutMs;
  let guidedAuth = false;
  let guidedComposer = false;

  while (Date.now() < deadline) {
    try {
      const authenticated = await isSessionAuthenticated(page);
      if (!authenticated) {
        if (!guidedAuth && Date.now() - start > 1_000) {
          guidedAuth = true;
          log("当前尚未登录测试账号，请在浏览器窗口完成登录并选好模型，登录完成后脚本会自动开始...");
        }
        await sleep(700);
        continue;
      }

      const composer = page.getByTestId("chat-composer").locator("textarea");
      const sendBtn = page.getByRole("button", { name: "Send" });
      const approvalVisible = await page.getByTestId("approval-panel").isVisible().catch(() => false);
      const askVisible = await page.getByTestId("ask-user-card").isVisible().catch(() => false);
      const composerReady =
        (await composer.isVisible().catch(() => false)) &&
        (await sendBtn.isVisible().catch(() => false)) &&
        (await sendBtn.isEnabled().catch(() => false));
      if (composerReady && !approvalVisible && !askVisible) {
        return;
      }
      if (!guidedComposer && Date.now() - start > 5_000) {
        guidedComposer = true;
        log("已登录，等待聊天输入框就绪（如未选择模型或有引导遮罩，请在浏览器窗口中处理）...");
      }
    } catch {
      // Keep polling while page hydrates or user completes login.
    }
    await sleep(500);
  }
  throw new Error(`等待聊天页面就绪超时（${timeoutMs}ms）。请确认服务已启动、已登录且已配置可用模型。`);
}

/**
 * Reads the currently active session_id from SessionPanel DOM if visible.
 * @param {import("@playwright/test").Page} page
 * @returns {Promise<string | null>}
 */
export async function readActiveSessionId(page) {
  try {
    return await page.evaluate(() => {
      const active = document.querySelector('[data-testid="session-item"][data-active="true"]');
      return active?.getAttribute("data-session-id") ?? null;
    });
  } catch {
    return null;
  }
}

/**
 * Sets the composer permission mode via the toolbar dropdown.
 * @param {import("@playwright/test").Page} page
 * @param {"manual" | "auto" | "full_access"} mode
 */
export async function setPermissionMode(page, mode) {
  const targetLabel = APPROVAL_LABEL_MAP[mode];
  if (!targetLabel) return;
  const trigger = page.getByRole("button", { name: "权限模式" });
  if (!(await trigger.isVisible().catch(() => false))) return;
  const currentText = (await trigger.innerText().catch(() => "")).trim();
  if (currentText.includes(targetLabel)) return;
  await trigger.click();
  const option = page.getByRole("menuitemradio").filter({ hasText: targetLabel }).first();
  await option.waitFor({ state: "visible", timeout: 5_000 });
  await option.click();
}

/**
 * Clicks the New Session button in the SessionPanel (expanding the sidebar if collapsed).
 * @param {import("@playwright/test").Page} page
 */
export async function createNewSession(page) {
  const newBtn = page.getByRole("button", { name: "新建会话" });
  if (!(await newBtn.isVisible().catch(() => false))) {
    const toggle = page.locator(".session-history-toggle").first();
    if (await toggle.isVisible().catch(() => false)) {
      await toggle.click().catch(() => {});
      await sleep(300);
    }
  }
  const previousId = await readActiveSessionId(page);
  if (await newBtn.isVisible().catch(() => false)) {
    await newBtn.click();
    await sleep(400);
    const deadline = Date.now() + 8_000;
    while (Date.now() < deadline) {
      const currentId = await readActiveSessionId(page);
      const assistantCount = await page
        .locator('article[data-message-role="assistant"]')
        .count()
        .catch(() => 0);
      if ((currentId && currentId !== previousId) || assistantCount === 0) {
        return currentId;
      }
      await sleep(250);
    }
  }
  return readActiveSessionId(page);
}

/**
 * Counts assistant message articles currently rendered in the transcript.
 * @param {import("@playwright/test").Page} page
 */
export async function countAssistantMessages(page) {
  return page.locator('article[data-message-role="assistant"]').count().catch(() => 0);
}

/**
 * Checks if ChatErrorNotice or inline failure alert is visible in the latest assistant turn.
 * @param {import("@playwright/test").Page} page
 * @returns {Promise<{ message: string, code: string | null } | null>}
 */
export async function detectChatErrorNotice(page) {
  try {
    const notice = page.getByTestId("chat-error-notice").last();
    if (await notice.isVisible().catch(() => false)) {
      const message = (await notice.innerText().catch(() => "")).trim();
      const codeEl = notice.getByTestId("chat-error-code");
      const code = (await codeEl.isVisible().catch(() => false))
        ? (await codeEl.innerText().catch(() => "")).trim()
        : null;
      return { message: message || "聊天区域出现错误提示", code };
    }
    const lastAssistant = page.locator('article[data-message-role="assistant"]').last();
    if (await lastAssistant.isVisible().catch(() => false)) {
      const failAlert = lastAssistant.getByRole("alert").filter({ hasText: "回复失败" }).first();
      if (await failAlert.isVisible().catch(() => false)) {
        return { message: "最新助手消息标记为回复失败", code: null };
      }
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * Fills and sends a prompt in the ChatInput composer.
 * @param {import("@playwright/test").Page} page
 * @param {string} prompt
 */
export async function sendChatPrompt(page, prompt) {
  const textarea = page.getByTestId("chat-composer").locator("textarea");
  await textarea.waitFor({ state: "visible", timeout: 15_000 });
  await textarea.fill(prompt);
  const sendBtn = page.getByRole("button", { name: "Send" });
  await sendBtn.waitFor({ state: "visible", timeout: 15_000 });
  await sendBtn.click();
}

/**
 * Handles an active ApprovalPanel according to the configured policy.
 * When `autoApprove` is true (default), `manual` approval prompts are automatically approved.
 * @param {import("@playwright/test").Page} page
 * @param {"manual" | "approve" | "reject" | "forbid"} policy
 * @param {{ headless?: boolean, autoApprove?: boolean, log?: (msg: string) => void }} [options]
 * @returns {Promise<any | null>}
 */
export async function handleApprovalIfVisible(page, policy, options = {}) {
  const panel = page.getByTestId("approval-panel");
  if (!(await panel.isVisible().catch(() => false))) return null;
  const busy = await panel.getAttribute("aria-busy").catch(() => null);
  if (busy === "true") return null;

  const details = await panel.evaluate((el) => {
    const title = el.querySelector("h2")?.textContent?.trim() ?? "";
    const status = el.querySelector('[data-testid="approval-status"]')?.getAttribute("data-status") ?? "";
    const argsText =
      el.querySelector('[data-testid="approval-change-preview"]')?.textContent?.trim() ||
      el.querySelector('[data-testid="approval-arguments"]')?.textContent?.trim() ||
      "";
    const bodyText = el.textContent?.trim().slice(0, 600) ?? "";
    return { title, status, argsText, bodyText };
  }).catch(() => ({ title: "", status: "", argsText: "", bodyText: "" }));

  const autoApprove = options.autoApprove !== false;
  const log = options.log ?? (() => {});

  if (policy === "manual" && !autoApprove && !options.headless) {
    log(`检测到待审批操作（manual 模式）：请直接在浏览器窗口点击“允许本次操作”或“拒绝”。`);
    return {
      kind: "approval",
      action: "waiting_human",
      policy,
      detail: redactValue(details),
      at: new Date().toISOString(),
    };
  }

  if (policy === "approve" || (policy === "manual" && autoApprove)) {
    const approveBtn = panel.getByRole("button", { name: "允许本次操作" });
    if (await approveBtn.isVisible().catch(() => false)) {
      await sleep(600);
      await approveBtn.click();
      await sleep(350);
      return {
        kind: "approval",
        action: "approved",
        policy,
        detail: redactValue(details),
        at: new Date().toISOString(),
      };
    }
  }

  // reject, forbid, or headless fallback -> safely reject.
  const rejectBtn = panel.getByRole("button", { name: "拒绝" });
  if (await rejectBtn.isVisible().catch(() => false)) {
    await sleep(600);
    await rejectBtn.click();
    await sleep(350);
    return {
      kind: "approval",
      action: policy === "forbid" ? "rejected_policy_violation" : "rejected",
      policy,
      detail: redactValue(details),
      at: new Date().toISOString(),
    };
  }

  return null;
}

/**
 * Handles an active AskUserPanel (single or multi-question).
 * Always picks the first option (or fills fallbackText for free-text questions).
 * @param {import("@playwright/test").Page} page
 * @param {{ fallbackText?: string | null }} [options]
 * @returns {Promise<any | null>}
 */
export async function handleAskUserIfVisible(page, options = {}) {
  const card = page.getByTestId("ask-user-card");
  if (!(await card.isVisible().catch(() => false))) return null;
  const busy = await card.getAttribute("aria-busy").catch(() => null);
  if (busy === "true") return null;

  const fallbackText = options.fallbackText ?? "请按推荐的默认方案继续，并注明你的假设。";
  /** @type {Array<{ question: string, answer: string }>} */
  const answers = [];

  for (let step = 0; step < 8; step += 1) {
    if (!(await card.isVisible().catch(() => false))) break;
    const questionText = (await card.locator("p").first().innerText().catch(() => "")).trim();
    const textArea = card.getByRole("textbox", { name: "回答内容" });
    const radio = card.locator('button[role="radio"]').first();
    const checkbox = card.locator('button[role="checkbox"]').first();
    let chosen = "";

    if (await textArea.isVisible().catch(() => false)) {
      await textArea.fill(fallbackText);
      chosen = fallbackText;
    } else if (await checkbox.isVisible().catch(() => false)) {
      const checked = await checkbox.getAttribute("aria-checked");
      if (checked !== "true") await checkbox.click();
      chosen = (await checkbox.innerText().catch(() => "option-1")).trim();
    } else if (await radio.isVisible().catch(() => false)) {
      await radio.click();
      chosen = (await radio.innerText().catch(() => "option-1")).trim();
    } else {
      const customInput = card.getByRole("textbox", { name: "其他回答" });
      if (await customInput.isVisible().catch(() => false)) {
        await customInput.fill(fallbackText);
        chosen = fallbackText;
      }
    }
    answers.push({ question: questionText, answer: chosen });

    // Brief pause before submitting to avoid burst 429 rate limiting right after the model response.
    await sleep(600);

    const nextBtn = card.getByRole("button", { name: "下一题" });
    const submitBtn = card.getByTestId("ask-user-submit");
    if (await nextBtn.isVisible().catch(() => false)) {
      await nextBtn.click();
      await sleep(250);
      continue;
    }
    if (await submitBtn.isVisible().catch(() => false)) {
      await submitBtn.click();
      await sleep(350);
      break;
    }
    break;
  }

  return {
    kind: "ask_user",
    answers: redactValue(answers),
    at: new Date().toISOString(),
  };
}

/**
 * Attempts to select options/date inside the latest assistant message's GenUI/Rich card
 * and click "加入输入框" to stage ui_selection references.
 * @param {import("@playwright/test").Page} page
 * @param {{ max_select?: number, add_to_composer?: boolean }} [config]
 * @returns {Promise<any | null>}
 */
export async function handleGenuiCardInteraction(page, config = {}) {
  const maxSelect = Math.max(1, Number(config.max_select ?? 2));
  const addToComposer = config.add_to_composer !== false;
  const assistant = page.locator('article[data-message-role="assistant"]').last();
  if (!(await assistant.isVisible().catch(() => false))) return null;

  /** @type {string[]} */
  const selectedLabels = [];

  // v2/v3 Rich interactive options
  const richOptions = assistant.locator('[data-testid="rich-choice-option"]:not([disabled])');
  const richCount = await richOptions.count().catch(() => 0);
  if (richCount > 0) {
    const limit = Math.min(maxSelect, richCount);
    for (let i = 0; i < limit; i += 1) {
      const opt = richOptions.nth(i);
      const checked = await opt.getAttribute("aria-checked").catch(() => null);
      if (checked !== "true") {
        await opt.click();
      }
      selectedLabels.push((await opt.innerText().catch(() => `option-${i}`)).trim());
    }
    const richDate = assistant.locator('[data-testid="rich-date-input"]:not([disabled])').first();
    if (await richDate.isVisible().catch(() => false)) {
      await richDate.fill("2027-01-12");
      selectedLabels.push("date:2027-01-12");
    }
    let added = false;
    if (addToComposer) {
      const addBtn = assistant.locator('[data-testid="rich-add-to-composer"]:not([disabled])').first();
      if (await addBtn.isVisible().catch(() => false)) {
        await addBtn.click();
        added = true;
        await sleep(250);
      }
    }
    const chipsText = await page
      .getByTestId("chat-composer")
      .getByTestId("reference-chip-list")
      .innerText()
      .catch(() => "");
    return {
      kind: "genui_card",
      protocol: "rich_v2_v3",
      selected_labels: selectedLabels,
      added_to_composer: added,
      composer_chips: chipsText.trim(),
      at: new Date().toISOString(),
    };
  }

  // v1 GenUI block options
  const v1Block = assistant.getByTestId("genui-block").first();
  if (await v1Block.isVisible().catch(() => false)) {
    const opts = v1Block.locator('button[role="checkbox"]:not([disabled]), button[role="radio"]:not([disabled])');
    const optCount = await opts.count().catch(() => 0);
    if (optCount > 0) {
      const limit = Math.min(maxSelect, optCount);
      for (let i = 0; i < limit; i += 1) {
        const opt = opts.nth(i);
        await opt.click();
        selectedLabels.push((await opt.innerText().catch(() => `option-${i}`)).trim());
      }
    }
    const v1Date = v1Block.getByTestId("genui-date-input");
    if (await v1Date.isVisible().catch(() => false)) {
      await v1Date.fill("2027-01-12");
      selectedLabels.push("date:2027-01-12");
    }
    let added = false;
    if (addToComposer) {
      const addBtn = v1Block.getByRole("button", { name: "加入输入框" }).first();
      if (await addBtn.isVisible().catch(() => false)) {
        await addBtn.click();
        added = true;
        await sleep(250);
      }
    }
    const chipsText = await page
      .getByTestId("chat-composer")
      .getByTestId("reference-chip-list")
      .innerText()
      .catch(() => "");
    return {
      kind: "genui_card",
      protocol: "genui_v1",
      selected_labels: selectedLabels,
      added_to_composer: added,
      composer_chips: chipsText.trim(),
      at: new Date().toISOString(),
    };
  }

  return null;
}

/**
 * Extracts rendering snapshot from the latest assistant message and settings cards.
 * @param {import("@playwright/test").Page} page
 */
export async function extractLatestAssistantSnapshot(page) {
  try {
    return await page.evaluate(() => {
      const assistants = document.querySelectorAll('article[data-message-role="assistant"]');
      const last = assistants.length > 0 ? assistants[assistants.length - 1] : null;
      const contentEl = last?.querySelector("[data-message-content]") ?? null;
      const text = (contentEl?.textContent ?? last?.textContent ?? "").trim();
      const settingsCards = Array.from(document.querySelectorAll('[data-testid="chat-settings-card"]')).map(
        (el) => ({
          card_id: el.getAttribute("data-card-id"),
          target_id: el.getAttribute("data-target-id"),
          status: el.getAttribute("data-status"),
          read_only: el.getAttribute("data-readonly") === "true",
        }),
      );
      const activityBtn = last?.querySelector("button[aria-expanded]");
      const navButtons = last
        ? Array.from(last.querySelectorAll('[data-testid="restricted-nav-button"]')).map((el) => ({
            text: (el.textContent ?? "").trim(),
            disabled: el.hasAttribute("disabled"),
          }))
        : [];
      return {
        text,
        rich_block_count: last ? last.querySelectorAll('[data-testid="rich-block"]').length : 0,
        rich_fallback_count: last ? last.querySelectorAll('[data-testid="rich-fallback"]').length : 0,
        genui_block_count: last ? last.querySelectorAll('[data-testid="genui-block"]').length : 0,
        genui_fallback_count: last ? last.querySelectorAll('[data-testid="genui-fallback"]').length : 0,
        schedule_provenance: last
          ? Array.from(last.querySelectorAll('[data-testid="rich-schedule-provenance"]')).map((el) =>
              (el.textContent ?? "").trim(),
            )
          : [],
        settings_cards: settingsCards,
        nav_buttons: navButtons,
        has_raw_protocol: /:::otaku-ui/.test(text),
        activity_summary: activityBtn?.textContent?.trim() ?? null,
      };
    });
  } catch {
    return {
      text: "",
      rich_block_count: 0,
      rich_fallback_count: 0,
      genui_block_count: 0,
      genui_fallback_count: 0,
      schedule_provenance: [],
      settings_cards: [],
      nav_buttons: [],
      has_raw_protocol: false,
      activity_summary: null,
    };
  }
}

const TOOL_ERROR_STATES = new Set(["failed", "timed_out", "unknown_outcome"]);
const TRAJECTORY_KINDS = new Set([
  "model",
  "tool",
  "approval_wait",
  "user_input_wait",
  "compaction",
  "reconciliation_wait",
]);
const PAYLOAD_KINDS_OF_INTEREST = new Set(["tool_arguments", "tool_result", "approval_detail"]);
const MAX_PAYLOAD_SLOTS = 40;
const MAX_PAYLOAD_BODY_CHARS = 2000;
const USAGE_COUNTER_KEYS = ["input", "output", "total", "cache_read", "cache_miss", "reasoning"].map(
  (name) => `${name}_tokens`,
);

function sanitizePayloadBody(value) {
  const safe = redactValue(value);
  if (typeof safe === "string") {
    return truncateString(safe, MAX_PAYLOAD_BODY_CHARS);
  }
  try {
    const serialized = JSON.stringify(safe);
    if (serialized.length <= MAX_PAYLOAD_BODY_CHARS) {
      return safe;
    }
    return truncateString(serialized, MAX_PAYLOAD_BODY_CHARS);
  } catch {
    return "[UNSERIALIZABLE]";
  }
}

function minEvidenceSequence(op) {
  const evidence = Array.isArray(op?.evidence) ? op.evidence : [];
  let min = null;
  for (const item of evidence) {
    const seq = item?.sequence;
    if (typeof seq === "number" && Number.isFinite(seq)) {
      if (min === null || seq < min) min = seq;
    }
  }
  return min;
}

/**
 * Queries authoritative Run status, transcript entry, optional Inspector export,
 * and best-effort tool payload slots over same-origin browser cookies.
 * @param {import("@playwright/test").Page} page
 * @param {string | null} sessionId
 * @param {string | null} runId
 */
export async function fetchAuthoritativeRunArtifacts(page, sessionId, runId) {
  if (!sessionId || !runId) {
    return {
      run_status: null,
      transcript_entry: null,
      inspector_export: null,
      inspector_available: false,
      tool_payloads: {},
      payload_capture_status: "unavailable",
    };
  }
  const result = await page
    .evaluate(
      async ({ sid, rid, maxSlots, wantedKinds }) => {
        async function safeJson(url) {
          try {
            const resp = await fetch(url, { credentials: "same-origin", cache: "no-store" });
            if (!resp.ok) return { ok: false, status: resp.status, body: null };
            const body = await resp.json();
            return { ok: true, status: resp.status, body };
          } catch (err) {
            return { ok: false, status: 0, body: { error: String(err) } };
          }
        }
        const encSid = encodeURIComponent(sid);
        const encRid = encodeURIComponent(rid);
        const base = `/api/v2/agent/sessions/${encSid}/runs/${encRid}`;
        const [runResp, transcriptResp, inspectorResp, payloadsResp] = await Promise.all([
          safeJson(base),
          safeJson(`/api/v2/agent/sessions/${encSid}/transcript?limit=100`),
          safeJson(`${base}/inspector/export`),
          safeJson(`${base}/inspector/payloads`),
        ]);

        const slotResults = [];
        if (payloadsResp.ok && Array.isArray(payloadsResp.body?.payloads)) {
          const candidates = payloadsResp.body.payloads
            .filter(
              (desc) =>
                desc &&
                typeof desc.slot_id === "string" &&
                wantedKinds.includes(desc.kind) &&
                desc.capture_state === "available",
            )
            .slice(0, maxSlots);

          const fetched = await Promise.all(
            candidates.map(async (desc) => {
              const slotResp = await safeJson(
                `${base}/inspector/payloads/${encodeURIComponent(desc.slot_id)}`,
              );
              if (!slotResp.ok || !slotResp.body) return null;
              return {
                slot_id: desc.slot_id,
                operation_id: desc.operation_id ?? null,
                kind: desc.kind,
                capture_state: desc.capture_state,
                content: slotResp.body?.body?.content ?? null,
              };
            }),
          );
          for (const item of fetched) {
            if (item) slotResults.push(item);
          }
        }

        return { runResp, transcriptResp, inspectorResp, payloadsResp, slotResults };
      },
      {
        sid: sessionId,
        rid: runId,
        maxSlots: MAX_PAYLOAD_SLOTS,
        wantedKinds: Array.from(PAYLOAD_KINDS_OF_INTEREST),
      },
    )
    .catch(() => null);

  if (!result) {
    return {
      run_status: null,
      transcript_entry: null,
      inspector_export: null,
      inspector_available: false,
      tool_payloads: {},
      payload_capture_status: "unavailable",
    };
  }

  let transcriptEntry = null;
  if (result.transcriptResp.ok && result.transcriptResp.body) {
    const entries = Array.isArray(result.transcriptResp.body.entries)
      ? result.transcriptResp.body.entries
      : [];
    const matched = entries.filter((e) => e.run_id === runId && e.role === "assistant");
    transcriptEntry = matched.length > 0 ? matched[matched.length - 1] : null;
  }

  /** @type {Record<string, { arguments?: unknown, result?: unknown, approval_detail?: unknown }>} */
  const toolPayloads = {};
  for (const item of result.slotResults ?? []) {
    if (!item.operation_id) continue;
    if (!toolPayloads[item.operation_id]) toolPayloads[item.operation_id] = {};
    const sanitized = sanitizePayloadBody(item.content);
    if (item.kind === "tool_arguments") {
      toolPayloads[item.operation_id].arguments = sanitized;
    } else if (item.kind === "tool_result") {
      toolPayloads[item.operation_id].result = sanitized;
    } else if (item.kind === "approval_detail") {
      toolPayloads[item.operation_id].approval_detail = sanitized;
    }
  }

  const payloadCaptureStatus = !result.payloadsResp?.ok
    ? "unavailable"
    : Object.keys(toolPayloads).length > 0
      ? "captured"
      : "disabled_or_empty";

  const inspectorAvailable = Boolean(result.inspectorResp.ok && result.inspectorResp.body);
  return {
    run_status: result.runResp.ok ? redactValue(result.runResp.body) : null,
    transcript_entry: transcriptEntry ? redactValue(transcriptEntry) : null,
    inspector_export: inspectorAvailable ? redactValue(result.inspectorResp.body) : null,
    inspector_available: inspectorAvailable,
    tool_payloads: toolPayloads,
    payload_capture_status: payloadCaptureStatus,
  };
}

/**
 * Extracts normalized trace-v1 tool operations, causal execution trajectory,
 * compaction/model metrics, and non-rejected tool errors from an Inspector export.
 * @param {any} inspectorExport
 * @param {Record<string, { arguments?: unknown, result?: unknown, approval_detail?: unknown }>} [toolPayloads]
 */
export function summarizeInspectorExport(inspectorExport, toolPayloads = {}) {
  if (!inspectorExport || typeof inspectorExport !== "object") {
    return {
      tool_operations: [],
      tool_errors: [],
      trajectory: [],
      trajectory_summary: "",
      compaction_triggered: false,
      model_call_count: 0,
      run_usage: null,
      health: null,
    };
  }

  const rawOperations = Array.isArray(inspectorExport.operations) ? inspectorExport.operations : [];
  const relations = Array.isArray(inspectorExport.relations) ? inspectorExport.relations : [];

  // Map operation_id -> causal incoming relations (model_proposed, requested_wait, resolved_wait, ...)
  /** @type {Map<string, Array<{ kind: string, from_operation_id: string }>>} */
  const causedByMap = new Map();
  for (const rel of relations) {
    if (!rel || typeof rel.to_operation_id !== "string" || typeof rel.kind !== "string") continue;
    if (rel.kind === "contains") continue;
    if (!causedByMap.has(rel.to_operation_id)) causedByMap.set(rel.to_operation_id, []);
    causedByMap.get(rel.to_operation_id)?.push({
      kind: rel.kind,
      from_operation_id: rel.from_operation_id ?? "",
    });
  }

  const indexed = rawOperations.map((op, index) => ({
    op,
    index,
    seq: minEvidenceSequence(op),
    startAt: typeof op?.timing?.start_at === "string" ? op.timing.start_at : null,
  }));
  indexed.sort((a, b) => {
    if (a.seq !== null && b.seq !== null && a.seq !== b.seq) return a.seq - b.seq;
    if (a.seq !== null && b.seq === null) return -1;
    if (a.seq === null && b.seq !== null) return 1;
    if (a.startAt && b.startAt && a.startAt !== b.startAt) return a.startAt.localeCompare(b.startAt);
    return a.index - b.index;
  });

  /** @type {any[]} */
  const toolOperations = [];
  /** @type {any[]} */
  const trajectory = [];
  let compactionTriggered = false;
  let modelCallCount = 0;

  const usageSum = Object.fromEntries(USAGE_COUNTER_KEYS.map((key) => [key, 0]));
  let sawModelUsage = false;

  for (const { op, seq } of indexed) {
    if (!op || typeof op !== "object") continue;
    const kind = String(op.kind ?? op.operation_type ?? op.type ?? "unknown");
    const ids = op.ids && typeof op.ids === "object" ? op.ids : {};
    const facts = op.facts && typeof op.facts === "object" ? op.facts : null;
    const executionState = String(op.execution_state ?? op.status ?? op.outcome ?? "unknown");
    const durationMs =
      op.timing?.duration_ms ??
      facts?.latency_ms ??
      op.duration_ms ??
      null;
    const safeCode = op.safe_code ?? op.safe_error_code ?? op.error_code ?? op.error?.code ?? null;
    const operationId = op.operation_id ?? op.id ?? null;
    const causedBy = operationId ? (causedByMap.get(operationId) ?? []) : [];
    const payloadEntry = operationId && toolPayloads[operationId] ? toolPayloads[operationId] : null;

    if (kind === "tool" || Boolean(ids.capability_id) || Boolean(op.capability_id)) {
      const capabilityId = ids.capability_id ?? op.capability_id ?? null;
      const actionId = ids.action_id ?? op.action_id ?? null;
      const name =
        capabilityId && actionId
          ? `${capabilityId}.${actionId}`
          : capabilityId ?? actionId ?? op.label ?? op.name ?? "unknown_tool";
      const toolRecord = {
        operation_id: operationId,
        seq,
        name,
        capability_id: capabilityId,
        action_id: actionId,
        invocation_id: ids.invocation_id ?? null,
        model_call_id: ids.model_call_id ?? null,
        step_id: ids.step_id ?? null,
        execution_state: executionState,
        status: executionState,
        duration_ms: durationMs,
        safe_code: safeCode,
        caused_by: causedBy.map((item) => ({ ...item })),
        facts,
        ...(payloadEntry?.arguments !== undefined ? { arguments: payloadEntry.arguments } : {}),
        ...(payloadEntry?.result !== undefined ? { result: payloadEntry.result } : {}),
      };
      toolOperations.push(toolRecord);
      trajectory.push({
        seq,
        kind: "tool",
        operation_id: operationId,
        label: name,
        execution_state: executionState,
        duration_ms: durationMs,
        safe_code: safeCode,
        caused_by: causedBy.map((item) => ({ ...item })),
        ...(payloadEntry?.arguments !== undefined ? { arguments: payloadEntry.arguments } : {}),
        ...(payloadEntry?.result !== undefined ? { result: payloadEntry.result } : {}),
      });
      continue;
    }

    if (!TRAJECTORY_KINDS.has(kind)) continue;

    if (kind === "model") {
      modelCallCount += 1;
      const callKind = facts?.call_kind ?? op.role?.role ?? "main";
      const decisionKind = facts?.decision_kind ?? null;
      const finishReason = facts?.finish_reason ?? null;
      const modelUsage = facts?.usage && typeof facts.usage === "object" ? facts.usage : null;
      if (modelUsage) {
        for (const key of Object.keys(usageSum)) {
          const val = modelUsage[key];
          if (typeof val === "number" && Number.isFinite(val)) {
            usageSum[key] += val;
            sawModelUsage = true;
          }
        }
      }
      trajectory.push({
        seq,
        kind: "model",
        operation_id: operationId,
        label: `model(${callKind})`,
        execution_state: executionState,
        duration_ms: durationMs,
        safe_code: safeCode,
        caused_by: causedBy.map((item) => ({ ...item })),
        decision_kind: decisionKind,
        finish_reason: finishReason,
        usage: modelUsage,
      });
    } else if (kind === "compaction") {
      compactionTriggered = true;
      trajectory.push({
        seq,
        kind: "compaction",
        operation_id: operationId,
        label: "compaction",
        execution_state: executionState,
        duration_ms: durationMs,
        safe_code: safeCode,
        caused_by: causedBy.map((item) => ({ ...item })),
      });
    } else {
      trajectory.push({
        seq,
        kind,
        operation_id: operationId,
        label: kind,
        execution_state: executionState,
        duration_ms: durationMs,
        safe_code: safeCode,
        caused_by: causedBy.map((item) => ({ ...item })),
        ...(payloadEntry?.approval_detail !== undefined ? { approval_detail: payloadEntry.approval_detail } : {}),
      });
    }
  }

  // Intentional approval rejection ("rejected") is valid security behavior, not a fatal tool crash.
  const toolErrors = toolOperations.filter((op) => {
    const st = String(op.execution_state ?? "").toLowerCase();
    return TOOL_ERROR_STATES.has(st) || (Boolean(op.safe_code) && st !== "rejected");
  });

  const trajectorySummary = trajectory
    .map((step) => {
      const dur = typeof step.duration_ms === "number" ? `, ${step.duration_ms}ms` : "";
      if (step.kind === "model") {
        const outcome = step.decision_kind ?? step.finish_reason ?? step.execution_state;
        return `model(${outcome}${dur})`;
      }
      if (step.kind === "tool") {
        const code = step.safe_code ? `:${step.safe_code}` : "";
        return `tool(${step.label}:${step.execution_state}${code}${dur})`;
      }
      return `${step.label}(${step.execution_state}${dur})`;
    })
    .join(" -> ");

  const fallbackUsage = inspectorExport.run?.usage && typeof inspectorExport.run.usage === "object"
    ? inspectorExport.run.usage
    : null;
  let runUsage = null;
  if (sawModelUsage) {
    const cacheHitRate =
      usageSum.input_tokens > 0
        ? Math.round((usageSum.cache_read_tokens / usageSum.input_tokens) * 1000) / 10
        : null;
    runUsage = { ...usageSum, cache_hit_rate: cacheHitRate };
  } else if (fallbackUsage) {
    const rawIn = fallbackUsage[USAGE_COUNTER_KEYS[0]];
    const rawCache = fallbackUsage[USAGE_COUNTER_KEYS[3]];
    const input = typeof rawIn === "number" ? rawIn : null;
    const cacheRead = typeof rawCache === "number" ? rawCache : null;
    const cacheHitRate =
      input !== null && input > 0 && cacheRead !== null
        ? Math.round((cacheRead / input) * 1000) / 10
        : null;
    runUsage = { ...fallbackUsage, cache_hit_rate: cacheHitRate };
  }

  return {
    tool_operations: toolOperations,
    tool_errors: toolErrors,
    trajectory,
    trajectory_summary: trajectorySummary,
    compaction_triggered: compactionTriggered,
    model_call_count: modelCallCount,
    run_usage: runUsage,
    health: inspectorExport.health ?? null,
  };
}

/**
 * Runs best-effort read-only business state probes (library stats/items and plans).
 * @param {import("@playwright/test").Page} page
 * @param {string[] | undefined} probes
 */
export async function captureStateProbe(page, probes) {
  if (!Array.isArray(probes) || probes.length === 0) return null;
  const needLibrary = probes.includes("library");
  const needPlans = probes.includes("plans");
  if (!needLibrary && !needPlans) return null;

  const raw = await page
    .evaluate(
      async ({ wantLib, wantPlans }) => {
        async function safeGet(url) {
          try {
            const resp = await fetch(url, { credentials: "same-origin", cache: "no-store" });
            if (!resp.ok) return { available: false, status: resp.status, data: null };
            return { available: true, status: resp.status, data: await resp.json() };
          } catch {
            return { available: false, status: 0, data: null };
          }
        }
        const out = {};
        if (wantLib) {
          out.library_stats = await safeGet("/api/v2/library/stats");
          out.library_items = await safeGet("/api/v2/library/items?limit=100");
        }
        if (wantPlans) {
          out.plans = await safeGet("/api/v2/plans?limit=100");
        }
        return out;
      },
      { wantLib: needLibrary, wantPlans: needPlans },
    )
    .catch(() => null);

  if (!raw) return null;

  /** @type {Record<string, unknown>} */
  const summary = { captured_at: new Date().toISOString() };
  if (raw.library_stats) {
    summary.library_stats = raw.library_stats.available ? raw.library_stats.data : { unavailable_status: raw.library_stats.status };
  }
  if (raw.library_items) {
    if (raw.library_items.available && raw.library_items.data) {
      const items = Array.isArray(raw.library_items.data.items)
        ? raw.library_items.data.items
        : Array.isArray(raw.library_items.data)
          ? raw.library_items.data
          : [];
      summary.library_item_count = items.length;
      summary.library_items = items.slice(0, 50).map((it) => ({
        item_id: it.item_id ?? it.id ?? null,
        media_id: it.media_id ?? null,
        title: it.title ?? it.custom_title ?? it.media?.title ?? null,
        status: it.status ?? null,
        rating: it.rating ?? null,
        tags: it.tags ?? [],
        notes: it.notes ?? null,
        updated_at: it.updated_at ?? null,
      }));
    } else {
      summary.library_items = { unavailable_status: raw.library_items.status };
    }
  }
  if (raw.plans) {
    if (raw.plans.available && Array.isArray(raw.plans.data)) {
      summary.plan_count = raw.plans.data.length;
      summary.plans = raw.plans.data.slice(0, 50).map((p) => ({
        plan_id: p.plan_id ?? p.id ?? null,
        media_id: p.media_id ?? null,
        plan_kind: p.plan_kind ?? null,
        status: p.status ?? null,
        payload: p.payload ?? null,
        updated_at: p.updated_at ?? null,
      }));
    } else {
      summary.plans = { unavailable_status: raw.plans.status };
    }
  }
  return redactValue(summary);
}

/**
 * Formats a safe network event object with redacted headers.
 * @param {import("@playwright/test").Response} response
 */
export function buildSafeNetworkEvent(response) {
  const req = response.request();
  return {
    method: req.method(),
    url: redactString(response.url()),
    status: response.status(),
    headers: redactHeaders(response.headers()),
    at: new Date().toISOString(),
  };
}
