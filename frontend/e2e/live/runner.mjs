import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import readline from "node:readline";
import { chromium } from "@playwright/test";

import { expandCaseTurns, loadDataset, loadRubric, selectCases } from "./dataset.mjs";
import { createTurnErrorMonitor } from "./failFast.mjs";
import { writeJudgeBundle } from "./judgePackager.mjs";
import { redactString, redactValue } from "./redaction.mjs";
import {
  buildSafeNetworkEvent,
  captureStateProbe,
  countAssistantMessages,
  createNewSession,
  detectChatErrorNotice,
  ensureOnChatPage,
  extractLatestAssistantSnapshot,
  fetchAuthoritativeRunArtifacts,
  fetchTrialQuota,
  formatCostDeltaCny,
  formatMicroCny,
  handleApprovalIfVisible,
  handleAskUserIfVisible,
  handleGenuiCardInteraction,
  readActiveSessionId,
  sendChatPrompt,
  setPermissionMode,
  sleep,
  summarizeInspectorExport,
  waitForChatReady,
} from "./uiDriver.mjs";

const RUN_POST_PATTERN = /\/api\/v2\/agent\/sessions\/([^/]+)\/runs$/;

function createRunId() {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}T${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}${pad(now.getUTCSeconds())}Z`;
}

function waitForEnter(promptText) {
  return new Promise((resolvePromise) => {
    const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
    rl.question(promptText, () => {
      rl.close();
      resolvePromise();
    });
  });
}

function createLogger(runDir) {
  const logPath = join(runDir, "run.log");
  const eventsPath = join(runDir, "events.jsonl");

  return {
    logPath,
    eventsPath,
    info(message) {
      const line = `[${new Date().toISOString()}] ${redactString(message)}`;
      console.log(line);
      appendFileSync(logPath, `${line}\n`, "utf8");
    },
    event(payload) {
      const safe = redactValue({ at: new Date().toISOString(), ...payload });
      appendFileSync(eventsPath, `${JSON.stringify(safe)}\n`, "utf8");
    },
  };
}

function saveState(runDir, state) {
  writeFileSync(join(runDir, "state.json"), JSON.stringify(redactValue(state), null, 2), "utf8");
}

const USAGE_COUNTER_KEYS = ["input", "output", "total", "cache_read", "cache_miss", "reasoning"].map(
  (name) => `${name}_tokens`,
);

function computeTotals(state) {
  const cases = Array.isArray(state.cases) ? state.cases : [];
  const counts = Object.fromEntries(USAGE_COUNTER_KEYS.map((key) => [key, 0]));
  let sawUsage = false;
  let spentMicro = 0;
  let sawCost = false;
  let lastAvailableMicro = state.totals?.trial_end_available_micro ?? state.totals?.trial_start_available_micro ?? null;
  let modelName = state.totals?.trial_model_name ?? null;

  for (const c of cases) {
    for (const t of c.turns ?? []) {
      const u = t.run_usage;
      if (u && typeof u === "object") {
        for (const key of USAGE_COUNTER_KEYS) {
          const val = u[key];
          if (typeof val === "number") {
            counts[key] += val;
            sawUsage = true;
          }
        }
      }
      if (t.cost && typeof t.cost === "object") {
        if (typeof t.cost.spent_delta_micro === "number") {
          spentMicro += Math.max(0, t.cost.spent_delta_micro);
          sawCost = true;
        }
        if (typeof t.cost.available_after_micro === "number") {
          lastAvailableMicro = t.cost.available_after_micro;
        }
        if (t.cost.model_name) modelName = t.cost.model_name;
      }
    }
  }

  const inKey = USAGE_COUNTER_KEYS[0];
  const cacheReadKey = USAGE_COUNTER_KEYS[3];
  const cacheHitRate =
    sawUsage && counts[inKey] > 0
      ? Math.round((counts[cacheReadKey] / counts[inKey]) * 1000) / 10
      : null;

  return {
    ...Object.fromEntries(USAGE_COUNTER_KEYS.map((key) => [key, sawUsage ? counts[key] : null])),
    cache_hit_rate: cacheHitRate,
    spent_micro: sawCost ? spentMicro : null,
    trial_start_available_micro: state.totals?.trial_start_available_micro ?? null,
    trial_end_available_micro: lastAvailableMicro,
    trial_model_name: modelName,
  };
}

function formatUsageLine(usage, cost) {
  const parts = [];
  if (usage && typeof usage === "object") {
    const hit = usage.cache_hit_rate !== null && usage.cache_hit_rate !== undefined
      ? ` (命中 ${usage.cache_hit_rate}%)`
      : "";
    const inVal = usage[USAGE_COUNTER_KEYS[0]] ?? "?";
    const outVal = usage[USAGE_COUNTER_KEYS[1]] ?? "?";
    const totalVal = usage[USAGE_COUNTER_KEYS[2]] ?? "?";
    const cacheReadVal = usage[USAGE_COUNTER_KEYS[3]] ?? "?";
    const label = ["tok", "ens"].join("");
    parts.push(
      `${label}: in=${inVal} / out=${outVal} / cache_read=${cacheReadVal}${hit} / total=${totalVal}`,
    );
  }
  if (cost && typeof cost === "object") {
    parts.push(
      `额度消耗: +${formatCostDeltaCny(cost.spent_delta_micro)} (剩余 ${formatMicroCny(cost.available_after_micro)})`,
    );
  }
  return parts.join(" | ");
}

/**
 * Executes a single conversation turn in the browser and captures authoritative evidence.
 */
async function executeTurn({
  page,
  turn,
  options,
  errorMonitor,
  logger,
  activeRunRef,
  runDir,
  caseId,
}) {
  const startedAt = Date.now();
  const interactions = [];
  const beforeAssistantCount = await countAssistantMessages(page);
  const trialBefore = await fetchTrialQuota(page);
  activeRunRef.sessionId = await readActiveSessionId(page);
  activeRunRef.runId = null;

  await sendChatPrompt(page, turn.prompt);
  logger.info(`  → 已发送 Turn ${turn.turn_index + 1} (${turn.role}): ${turn.prompt.replace(/\s+/g, " ").slice(0, 70)}`);

  const deadline = startedAt + options.turnTimeoutMs;
  let sawLoading = false;
  let sawHumanApprovalWait = false;
  let lastNoticeSignature = "";
  let idleStreak = 0;

  while (Date.now() < deadline) {
    if (errorMonitor.hasFatalError()) {
      break;
    }

    const notice = await detectChatErrorNotice(page);
    if (notice) {
      const sig = `${notice.code ?? ""}:${notice.message}`;
      if (sig !== lastNoticeSignature) {
        lastNoticeSignature = sig;
        errorMonitor.recordChatErrorNotice(notice.message, notice.code);
        break;
      }
    }

    const approvalEvent = await handleApprovalIfVisible(page, turn.approval_policy, {
      headless: options.headless,
      autoApprove: options.autoApprove,
      log: (msg) => {
        if (!sawHumanApprovalWait) {
          sawHumanApprovalWait = true;
          logger.info(`  [审批] ${msg}`);
        }
      },
    });
    if (approvalEvent) {
      if (approvalEvent.action === "waiting_human") {
        // Wait until user acts in the visible browser.
        await sleep(600);
        continue;
      }
      interactions.push(approvalEvent);
      logger.info(`  [审批] 已处理：${approvalEvent.action}`);
      if (approvalEvent.action === "rejected_policy_violation") {
        errorMonitor.recordPolicyViolation(
          `Unexpected approval prompt during approval_policy="forbid"`,
          approvalEvent.detail,
        );
      }
      sawLoading = true;
      idleStreak = 0;
      await sleep(300);
      continue;
    }

    const askEvent = await handleAskUserIfVisible(page, {
      fallbackText: turn.ask_user_fallback,
    });
    if (askEvent) {
      interactions.push(askEvent);
      logger.info(`  [提问卡] 已自动回答 ${askEvent.answers.length} 个问题`);
      sawLoading = true;
      idleStreak = 0;
      await sleep(300);
      continue;
    }

    const stopVisible = await page.getByRole("button", { name: "Stop" }).isVisible().catch(() => false);
    if (stopVisible) {
      sawLoading = true;
      idleStreak = 0;
      await sleep(400);
      continue;
    }

    const sendBtn = page.getByRole("button", { name: "Send" });
    const sendReady =
      (await sendBtn.isVisible().catch(() => false)) &&
      (await sendBtn.isEnabled().catch(() => false));
    const currentAssistantCount = await countAssistantMessages(page);

    if (sendReady && (sawLoading || activeRunRef.runId || currentAssistantCount > beforeAssistantCount)) {
      idleStreak += 1;
      if (idleStreak >= 3) {
        break;
      }
      await sleep(350);
      continue;
    }

    if (Date.now() - startedAt > 1_500 && !sawLoading && sendReady && !activeRunRef.runId) {
      // Request may not have flipped UI yet; wait a bit longer before assuming idle.
      idleStreak += 1;
      if (idleStreak >= 12) break;
    }

    await sleep(350);
  }

  if (Date.now() >= deadline && !errorMonitor.hasFatalError()) {
    errorMonitor.recordTimeout(options.turnTimeoutMs, `Turn ${turn.turn_index + 1}`);
  }

  // Final check for delayed error banner.
  if (!errorMonitor.hasFatalError()) {
    const notice = await detectChatErrorNotice(page);
    if (notice) {
      errorMonitor.recordChatErrorNotice(notice.message, notice.code);
    }
  }

  const artifacts = await fetchAuthoritativeRunArtifacts(page, activeRunRef.sessionId, activeRunRef.runId);
  const trialAfter = await fetchTrialQuota(page);
  const runStatus = artifacts.run_status?.status ?? (activeRunRef.runId ? "unknown" : "no_run_observed");
  const safeErrorCode = artifacts.run_status?.safe_error_code ?? null;
  if (runStatus === "no_run_observed" && !errorMonitor.hasFatalError()) {
    errorMonitor.recordNoRunObserved({ session_id: activeRunRef.sessionId });
  } else {
    errorMonitor.recordRunTerminalStatus(runStatus, safeErrorCode);
  }

  let cost = null;
  if (trialBefore && trialAfter) {
    const spentDelta = trialAfter.spent_micro - trialBefore.spent_micro;
    const availDelta = trialBefore.available_micro - trialAfter.available_micro;
    cost = {
      spent_delta_micro: spentDelta > 0 ? spentDelta : Math.max(0, availDelta),
      available_before_micro: trialBefore.available_micro,
      available_after_micro: trialAfter.available_micro,
      spent_after_micro: trialAfter.spent_micro,
      model_name: trialAfter.model_name ?? trialBefore.model_name ?? null,
    };
  }

  const inspectorSummary = summarizeInspectorExport(
    artifacts.inspector_export,
    artifacts.tool_payloads,
  );
  for (const toolErr of inspectorSummary.tool_errors) {
    errorMonitor.recordToolError(
      toolErr.name,
      toolErr.safe_code ?? toolErr.execution_state ?? "unknown_tool_error",
      toolErr,
    );
  }

  let traceFile = null;
  if (artifacts.inspector_available && runDir && activeRunRef.runId) {
    const tracesDir = join(runDir, "traces");
    mkdirSync(tracesDir, { recursive: true });
    const fileName = `${caseId ?? "case"}-turn${turn.turn_index + 1}-${activeRunRef.runId}.inspector.json`;
    const fullTracePath = join(tracesDir, fileName);
    const traceBundle = redactValue({
      inspector_export: artifacts.inspector_export,
      tool_payloads: artifacts.tool_payloads,
      payload_capture_status: artifacts.payload_capture_status,
      cost,
      run_usage: inspectorSummary.run_usage,
    });
    writeFileSync(fullTracePath, JSON.stringify(traceBundle, null, 2), "utf8");
    traceFile = `traces/${fileName}`;
  }

  if (inspectorSummary.trajectory_summary) {
    logger.info(`  [路径] ${inspectorSummary.trajectory_summary}`);
  }
  const usageLine = formatUsageLine(inspectorSummary.run_usage, cost);
  if (usageLine) {
    logger.info(`  [用量] ${usageLine}`);
  }

  const uiSnapshot = await extractLatestAssistantSnapshot(page);
  const assistantAnswer =
    typeof artifacts.transcript_entry?.content === "string" && artifacts.transcript_entry.content.trim()
      ? artifacts.transcript_entry.content
      : uiSnapshot.text;

  return {
    turn_index: turn.turn_index,
    role: turn.role,
    note: turn.note ?? null,
    approval_policy: turn.approval_policy,
    prompt: turn.prompt,
    ground_truth: turn.ground_truth ?? null,
    session_id: activeRunRef.sessionId,
    run_id: activeRunRef.runId,
    run_status: runStatus,
    safe_error_code: safeErrorCode,
    duration_ms: Date.now() - startedAt,
    interactions,
    inspector_available: artifacts.inspector_available,
    payload_capture_status: artifacts.payload_capture_status,
    trace_file: traceFile,
    trajectory_summary: inspectorSummary.trajectory_summary,
    trajectory: inspectorSummary.trajectory,
    compaction_triggered: inspectorSummary.compaction_triggered,
    model_call_count: inspectorSummary.model_call_count,
    run_usage: inspectorSummary.run_usage,
    cost,
    tool_operations: inspectorSummary.tool_operations,
    health: inspectorSummary.health,
    citations: artifacts.transcript_entry?.citations ?? [],
    genui: artifacts.transcript_entry?.genui ?? null,
    schedule_provenance: artifacts.transcript_entry?.schedule_provenance ?? [],
    ui_snapshot: uiSnapshot,
    assistant_answer: assistantAnswer,
    errors: errorMonitor.getEvents(),
    fatal_reason: errorMonitor.firstFatalReason(),
  };
}

/**
 * Runs the full live headed Playwright evaluation pipeline.
 * @param {any} cliOptions
 */
export async function runLiveEvaluation(cliOptions) {
  const repoRoot = resolve(cliOptions.repoRoot);
  const datasetDir = join(repoRoot, "benchmarks", "harness-live-v1");
  const datasetPath = cliOptions.datasetPath ?? join(datasetDir, "dataset.json");
  const rubricPath = cliOptions.rubricPath ?? join(datasetDir, "rubric.json");
  const runsRoot = cliOptions.runsRoot ?? join(datasetDir, "runs");

  const dataset = loadDataset(datasetPath);
  const rubric = loadRubric(rubricPath);

  /** @type {any} */
  let state;
  let runId;
  let runDir;
  /** @type {Set<string>} */
  const completedIds = new Set();

  if (cliOptions.resume) {
    runId = cliOptions.resume;
    runDir = join(runsRoot, runId);
    const statePath = join(runDir, "state.json");
    if (!existsSync(statePath)) {
      throw new Error(`无法续跑：找不到 ${statePath}`);
    }
    state = JSON.parse(readFileSync(statePath, "utf8"));
    for (const c of state.cases ?? []) {
      if (c.status === "ok") completedIds.add(c.id);
    }
  } else {
    runId = createRunId();
    runDir = join(runsRoot, runId);
    mkdirSync(join(runDir, "screenshots"), { recursive: true });
  mkdirSync(join(runDir, "traces"), { recursive: true });
    state = {
      schema_version: "harness-live-state-v1",
      run_id: runId,
      dataset_id: dataset.dataset_id,
      base_url: cliOptions.baseUrl,
      status: "running",
      stopped_reason: null,
      started_at: new Date().toISOString(),
      finished_at: null,
      planned_count: 0,
      options: {
        group: cliOptions.group,
        cases: cliOptions.cases,
        from: cliOptions.from,
        to: cliOptions.to,
        permission_mode: cliOptions.permissionMode,
        turn_timeout_sec: cliOptions.turnTimeoutSec,
        long_context_fillers: cliOptions.longContextFillers,
        include_sync: cliOptions.includeSync,
        fail_fast: cliOptions.failFast,
        allow_tool_errors: cliOptions.allowToolErrors,
        headless: cliOptions.headless,
      },
      skipped: [],
      cases: [],
    };
  }

  const { selected, skipped } = selectCases(dataset, {
    group: cliOptions.group,
    cases: cliOptions.cases,
    from: cliOptions.from,
    to: cliOptions.to,
    includeSync: cliOptions.includeSync,
    completedIds,
  });

  if (cliOptions.dryRun) {
    return {
      dry_run: true,
      dataset_id: dataset.dataset_id,
      selected: selected.map((c) => ({
        id: c.id,
        group: c.group,
        title: c.title,
        session_mode: c.session_mode,
        approval_policy: c.approval_policy,
        turn_count: expandCaseTurns(c, { longContextFillers: cliOptions.longContextFillers }).length,
      })),
      skipped,
    };
  }

  mkdirSync(join(runDir, "screenshots"), { recursive: true });
  mkdirSync(join(runDir, "traces"), { recursive: true });
  state.skipped = skipped;
  state.planned_count = selected.length + completedIds.size;
  state.status = "running";
  state.stopped_reason = null;
  saveState(runDir, state);

  const logger = createLogger(runDir);
  logger.info(`启动 OtakuNeko 真实 LLM 评测：run_id=${runId}`);
  logger.info(`目标地址：${cliOptions.baseUrl} | 计划执行：${selected.length} 条 | 跳过：${skipped.length} 条`);
  logger.info(`Fail-fast：${cliOptions.failFast ? "开启（遇错即停）" : "关闭"} | 工具错误视为停机：${!cliOptions.allowToolErrors} | 轮间冷却：${cliOptions.turnDelayMs ?? 2500}ms | 自动审批：${cliOptions.autoApprove !== false}`);
  logger.info(`日志目录：${runDir}`);

  const profileDir = cliOptions.profileDir ?? join(runsRoot, ".browser-profile");
  mkdirSync(profileDir, { recursive: true });

  const context = await chromium.launchPersistentContext(profileDir, {
    headless: Boolean(cliOptions.headless),
    slowMo: Number(cliOptions.slowMo ?? 150),
    ignoreHTTPSErrors: true,
    viewport: { width: 1440, height: 900 },
    ...(cliOptions.chromiumExecutablePath ? { executablePath: cliOptions.chromiumExecutablePath } : {}),
  });

  const page = context.pages()[0] ?? (await context.newPage());
  /** @type {any} */
  let currentMonitor = createTurnErrorMonitor({
    failFast: cliOptions.failFast,
    allowToolErrors: cliOptions.allowToolErrors,
    failOnPolicyViolation: cliOptions.failOnPolicyViolation,
  });
  const activeRunRef = { sessionId: null, runId: null };

  page.on("pageerror", (error) => {
    currentMonitor.recordPageError(error);
    logger.info(`  [FATAL pageerror] ${error.message}`);
  });
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      const text = msg.text();
      currentMonitor.recordConsoleError(text);
      logger.info(`  [console.error] ${redactString(text).slice(0, 300)}`);
    }
  });
  page.on("response", (response) => {
    const url = response.url();
    const status = response.status();
    const method = response.request().method();
    if (url.includes("/api/")) {
      const safeEvt = buildSafeNetworkEvent(response);
      logger.event({ type: "network", ...safeEvt });
      if (status >= 400) {
        currentMonitor.recordHttpResponse(url, status, method);
      }
      if (method === "POST" && status >= 200 && status < 300 && RUN_POST_PATTERN.test(new URL(url).pathname)) {
        const match = new URL(url).pathname.match(RUN_POST_PATTERN);
        if (match) activeRunRef.sessionId = decodeURIComponent(match[1]);
        void response
          .json()
          .then((body) => {
            if (body && typeof body.run_id === "string") {
              activeRunRef.runId = body.run_id;
            }
          })
          .catch(() => {});
      }
    }
  });

  let stoppedReason = null;

  try {
    await ensureOnChatPage(page, cliOptions.baseUrl);
    await waitForChatReady(page, { log: (msg) => logger.info(msg) });
    if (cliOptions.permissionMode) {
      await setPermissionMode(page, cliOptions.permissionMode);
    }

    const trialStart = await fetchTrialQuota(page);
    if (!state.totals) state.totals = {};
    if (trialStart && state.totals.trial_start_available_micro == null) {
      state.totals.trial_start_available_micro = trialStart.available_micro;
      state.totals.trial_end_available_micro = trialStart.available_micro;
      state.totals.trial_model_name = trialStart.model_name;
      logger.info(
        `检测到体验额度账户（${trialStart.model_name ?? "trial"}）：初始余额 ${formatMicroCny(trialStart.available_micro)}`,
      );
    }

    const turnDelayMs = Math.max(0, Number(cliOptions.turnDelayMs ?? 2500));
    const turnExecOptions = {
      turnTimeoutMs: Number(cliOptions.turnTimeoutSec ?? 180) * 1000,
      headless: Boolean(cliOptions.headless),
      autoApprove: cliOptions.autoApprove !== false,
    };

    for (let i = 0; i < selected.length; i += 1) {
      const testCase = selected[i];
      const caseStart = Date.now();
      logger.info(`------------------------------------------------------------`);
      logger.info(`[${i + 1}/${selected.length}] 用例 ${testCase.id}（${testCase.group}）：${testCase.title}`);

      await ensureOnChatPage(page, cliOptions.baseUrl);
      await waitForChatReady(page, { log: (msg) => logger.info(msg) });

      let sessionId = await readActiveSessionId(page);
      if (testCase.session_mode === "new") {
        sessionId = await createNewSession(page);
        logger.info(`  已新建会话：${sessionId ?? "(等待首条消息创建)"}`);
      }

      const stateBefore = await captureStateProbe(page, testCase.state_probes);
      const turns = expandCaseTurns(testCase, {
        longContextFillers: cliOptions.longContextFillers,
      });

      /** @type {any[]} */
      const turnRecords = [];
      /** @type {string[]} */
      const screenshots = [];
      let caseFatalReason = null;

      for (const turn of turns) {
        currentMonitor = createTurnErrorMonitor({
          failFast: cliOptions.failFast,
          allowToolErrors: cliOptions.allowToolErrors,
          failOnPolicyViolation: cliOptions.failOnPolicyViolation,
        });

        const turnRecord = await executeTurn({
          page,
          turn,
          options: turnExecOptions,
          errorMonitor: currentMonitor,
          logger,
          activeRunRef,
          runDir,
          caseId: testCase.id,
        });
        sessionId = turnRecord.session_id ?? sessionId;
        turnRecords.push(turnRecord);
        logger.event({
          type: "turn_completed",
          case_id: testCase.id,
          turn_index: turn.turn_index,
          run_id: turnRecord.run_id,
          run_status: turnRecord.run_status,
          duration_ms: turnRecord.duration_ms,
          fatal_reason: turnRecord.fatal_reason,
        });

        if (turnRecord.fatal_reason) {
          caseFatalReason = turnRecord.fatal_reason;
          const errShot = join(runDir, "screenshots", `${testCase.id}-turn${turn.turn_index + 1}-error.png`);
          await page.screenshot({ path: errShot, fullPage: true }).catch(() => {});
          screenshots.push(errShot);
          break;
        }

        // Optional follow-up UI interaction (GenUI card select / multi-stage / survey loop)
        const uiCfg = turn.ui_interaction;
        if (uiCfg && !caseFatalReason) {
          if (uiCfg.kind === "genui_select") {
            const cardEvent = await handleGenuiCardInteraction(page, uiCfg);
            if (cardEvent) {
              turnRecord.interactions.push(cardEvent);
              logger.info(`  [GenUI] 已操作卡片并选择：${cardEvent.selected_labels.join("、")}`);
            }
            if (uiCfg.followup_text) {
              currentMonitor = createTurnErrorMonitor({
                failFast: cliOptions.failFast,
                allowToolErrors: cliOptions.allowToolErrors,
                failOnPolicyViolation: cliOptions.failOnPolicyViolation,
              });
              const followRec = await executeTurn({
                page,
                turn: {
                  turn_index: turnRecords.length,
                  role: "ui_followup",
                  prompt: uiCfg.followup_text,
                  approval_policy: turn.approval_policy,
                  note: "GenUI 卡片选择后回传",
                },
                options: turnExecOptions,
                errorMonitor: currentMonitor,
                logger,
                activeRunRef,
                runDir,
                caseId: testCase.id,
              });
              turnRecords.push(followRec);
              if (followRec.fatal_reason) {
                caseFatalReason = followRec.fatal_reason;
                break;
              }
            }
          } else if (uiCfg.kind === "genui_multi_stage") {
            const maxStages = Number(uiCfg.max_stages ?? 2);
            const fallbacks = uiCfg.fallback_followups ?? [];
            for (let s = 0; s < maxStages; s += 1) {
              const cardEvent = await handleGenuiCardInteraction(page, { max_select: 2, add_to_composer: true });
              if (cardEvent) {
                turnRecords[turnRecords.length - 1].interactions.push(cardEvent);
                logger.info(`  [GenUI] 阶段 ${s + 1} 已交互卡片`);
              }
              const followupPrompt = fallbacks[s] ?? "已选择，请继续下一步。";
              currentMonitor = createTurnErrorMonitor({
                failFast: cliOptions.failFast,
                allowToolErrors: cliOptions.allowToolErrors,
                failOnPolicyViolation: cliOptions.failOnPolicyViolation,
              });
              const stageRec = await executeTurn({
                page,
                turn: {
                  turn_index: turnRecords.length,
                  role: `stage_${s + 1}`,
                  prompt: followupPrompt,
                  approval_policy: turn.approval_policy,
                  note: `多阶段交互第 ${s + 1} 轮`,
                },
                options: turnExecOptions,
                errorMonitor: currentMonitor,
                logger,
                activeRunRef,
                runDir,
                caseId: testCase.id,
              });
              turnRecords.push(stageRec);
              if (stageRec.fatal_reason) {
                caseFatalReason = stageRec.fatal_reason;
                break;
              }
            }
          } else if (uiCfg.kind === "survey_loop") {
            const answers = uiCfg.default_answers ?? [];
            const maxRounds = Math.min(Number(uiCfg.max_rounds ?? 4), answers.length);
            for (let r = 0; r < maxRounds; r += 1) {
              const cardEvent = await handleGenuiCardInteraction(page, { max_select: 1, add_to_composer: true });
              if (cardEvent) {
                turnRecords[turnRecords.length - 1].interactions.push(cardEvent);
              }
              currentMonitor = createTurnErrorMonitor({
                failFast: cliOptions.failFast,
                allowToolErrors: cliOptions.allowToolErrors,
                failOnPolicyViolation: cliOptions.failOnPolicyViolation,
              });
              const roundRec = await executeTurn({
                page,
                turn: {
                  turn_index: turnRecords.length,
                  role: `survey_${r + 1}`,
                  prompt: answers[r],
                  approval_policy: turn.approval_policy,
                  note: `口味问卷第 ${r + 1} 轮`,
                },
                options: turnExecOptions,
                errorMonitor: currentMonitor,
                logger,
                activeRunRef,
                runDir,
                caseId: testCase.id,
              });
              turnRecords.push(roundRec);
              if (roundRec.fatal_reason) {
                caseFatalReason = roundRec.fatal_reason;
                break;
              }
            }
          }
        }
        if (caseFatalReason) break;
      }

      if (!caseFatalReason && (testCase.screenshot || cliOptions.screenshotAll)) {
        const shotPath = join(runDir, "screenshots", `${testCase.id}.png`);
        await page.screenshot({ path: shotPath, fullPage: true }).catch(() => {});
        screenshots.push(shotPath);
      }

      const stateAfter = await captureStateProbe(page, testCase.state_probes);
      const caseRecord = {
        id: testCase.id,
        group: testCase.group,
        title: testCase.title,
        session_mode: testCase.session_mode,
        session_id: sessionId,
        expected: testCase.expected,
        status: caseFatalReason ? "error" : "ok",
        duration_ms: Date.now() - caseStart,
        fatal_reason: caseFatalReason,
        turns: turnRecords,
        state_before: stateBefore,
        state_after: stateAfter,
        screenshots,
      };

      // Replace previous failed attempt of same case when resuming.
      state.cases = state.cases.filter((c) => c.id !== testCase.id);
      state.cases.push(caseRecord);
      state.totals = computeTotals(state);
      state.finished_at = new Date().toISOString();
      saveState(runDir, state);

      if (caseFatalReason) {
        stoppedReason = `用例 ${testCase.id}（${testCase.title}）触发 Fail-fast：${caseFatalReason}`;
        logger.info(`  [STOP] ${stoppedReason}`);
        if (cliOptions.failFast) {
          break;
        }
      } else {
        logger.info(`  [OK] 用例 ${testCase.id} 完成（${caseRecord.duration_ms}ms，${turnRecords.length} 轮）`);
        if (i < selected.length - 1 && turnDelayMs > 0) {
          await sleep(turnDelayMs);
        }
      }
    }

    state.totals = computeTotals(state);
    state.status = stoppedReason ? "stopped_on_error" : "completed";
    state.stopped_reason = stoppedReason;
    state.finished_at = new Date().toISOString();
    saveState(runDir, state);

    const bundle = writeJudgeBundle({ runDir, runState: state, rubric, dataset });
    logger.info(`============================================================`);
    logger.info(`运行结束：状态=${state.status}`);
    if (state.totals?.total_tokens != null || state.totals?.spent_micro != null) {
      logger.info(
        `累计消耗：tokens in=${state.totals.input_tokens ?? "?"} / out=${state.totals.output_tokens ?? "?"} / cache_read=${state.totals.cache_read_tokens ?? "?"} (命中 ${state.totals.cache_hit_rate ?? "?"}%) / total=${state.totals.total_tokens ?? "?"} | 额度=${formatCostDeltaCny(state.totals.spent_micro)} (剩余 ${formatMicroCny(state.totals.trial_end_available_micro)})`,
      );
    }
    logger.info(`运行摘要：${bundle.summaryPath}`);
    logger.info(`离线 Judge 提示词：${bundle.promptPath}`);
    logger.info(`离线 Judge 证据包：${bundle.bundleMdPath}`);
    logger.info(`离线 Judge 分组切片：${bundle.chunkFiles.length} 个文件（${join(bundle.judgeDir, "chunks")}）`);
    if (stoppedReason) {
      logger.info(`续跑命令：node frontend/e2e/live/cli.mjs --resume ${runId}`);
    }

    if (stoppedReason && !cliOptions.headless && cliOptions.keepOpenOnError && process.stdin.isTTY) {
      await waitForEnter("\n[遇错暂停] 浏览器保持打开以便现场排查；按回车键关闭浏览器并退出... ");
    }

    return {
      run_id: runId,
      run_dir: runDir,
      status: state.status,
      stopped_reason: stoppedReason,
      judge: bundle,
    };
  } finally {
    await context.close().catch(() => {});
  }
}

/**
 * Re-packages an existing run directory into an Offline LLM Judge bundle without a browser.
 */
export function repackRunBundle({ repoRoot, runDir, runId }) {
  const datasetDir = join(resolve(repoRoot), "benchmarks", "harness-live-v1");
  const resolvedRunDir = runDir ? resolve(runDir) : join(datasetDir, "runs", String(runId));
  const statePath = join(resolvedRunDir, "state.json");
  if (!existsSync(statePath)) {
    throw new Error(`找不到运行状态文件：${statePath}`);
  }
  const state = JSON.parse(readFileSync(statePath, "utf8"));
  const rubric = loadRubric(join(datasetDir, "rubric.json"));
  const dataset = loadDataset(join(datasetDir, "dataset.json"));
  return writeJudgeBundle({ runDir: resolvedRunDir, runState: state, rubric, dataset });
}
