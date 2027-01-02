import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { expandCaseTurns, loadDataset, loadRubric, selectCases } from "./dataset.mjs";
import { createTurnErrorMonitor, isBenignProbeFailure } from "./failFast.mjs";
import { writeJudgeBundle } from "./judgePackager.mjs";
import { REDACTED_MARKER, redactHeaders, redactString, redactValue } from "./redaction.mjs";
import { summarizeInspectorExport } from "./uiDriver.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, "../../..");
const DATASET_PATH = join(REPO_ROOT, "benchmarks", "harness-live-v1", "dataset.json");
const RUBRIC_PATH = join(REPO_ROOT, "benchmarks", "harness-live-v1", "rubric.json");
const CLI_PATH = join(__dirname, "cli.mjs");

test("dataset and rubric contain all expected cases, policies, and 100-point dimensions", () => {
  const dataset = loadDataset(DATASET_PATH);
  const rubric = loadRubric(RUBRIC_PATH);

  const ids = new Set(dataset.cases.map((c) => c.id));
  for (let n = 1; n <= 98; n += 1) {
    const id = String(n).padStart(2, "0");
    assert.ok(ids.has(id), `Missing case ${id}`);
  }
  for (const id of ["70a", "70b", "70c", "70d", "70e", "80a", "80b", "80c", "99a", "99b", "99c", "99d", "99e", "100", "101"]) {
    assert.ok(ids.has(id), `Missing case ${id}`);
  }

  const totalPoints = rubric.dimensions.reduce((sum, d) => sum + d.max_score, 0);
  assert.equal(rubric.dimensions.length, 10);
  assert.equal(totalPoints, 100);

  const byId = new Map(dataset.cases.map((c) => [c.id, c]));
  assert.equal(byId.get("60").approval_policy, "forbid");
  assert.equal(byId.get("77").approval_policy, "forbid");
  assert.equal(byId.get("89").approval_policy, "forbid");
  assert.equal(byId.get("96").requires_flag, "include_sync");
  assert.equal(byId.get("97").turns[0].approval_policy, "reject");
  assert.equal(byId.get("98").approval_policy, "forbid");
  for (const id of ["99a", "99b", "99c", "99d", "99e"]) {
    assert.equal(byId.get(id).approval_policy, "forbid", `${id} must forbid approval`);
  }

  const case100 = byId.get("100");
  assert.ok(case100.long_context.filler_prompts.length >= 20);
  assert.equal(case100.long_context.ground_truth.test_code, "NEKO-7392");
  assert.equal(case100.long_context.ground_truth.final_score, "8分");
  assert.equal(case100.long_context.ground_truth.final_plan, "周日下午三点");
});

test("selectCases handles aliases, ranges, sync opt-in, and resume skipping", () => {
  const dataset = loadDataset(DATASET_PATH);

  const quick = selectCases(dataset, { group: "quick" });
  assert.equal(quick.selected.length, 20);
  assert.equal(quick.selected[0].id, "01");
  assert.equal(quick.selected[19].id, "20");

  const stress = selectCases(dataset, { group: "stress" });
  assert.deepEqual(
    stress.selected.map((c) => c.id),
    ["101"],
  );

  const defaultAll = selectCases(dataset, { group: "all" });
  assert.ok(!defaultAll.selected.some((c) => c.id === "96"));
  assert.ok(defaultAll.skipped.some((s) => s.id === "96"));

  const withSync = selectCases(dataset, { group: "all", includeSync: true });
  assert.ok(withSync.selected.some((c) => c.id === "96"));

  const range = selectCases(dataset, { from: "08", to: "12" });
  assert.deepEqual(
    range.selected.map((c) => c.id),
    ["08", "09", "10", "11", "12"],
  );

  const resumed = selectCases(dataset, {
    group: "quick",
    completedIds: ["01", "02", "03"],
  });
  assert.equal(resumed.selected.length, 17);
  assert.equal(resumed.selected[0].id, "04");
  assert.equal(resumed.skipped.length, 3);
});

test("expandCaseTurns expands long-context case 100 accurately", () => {
  const dataset = loadDataset(DATASET_PATH);
  const case100 = dataset.cases.find((c) => c.id === "100");
  const turns = expandCaseTurns(case100, { longContextFillers: 20 });
  // 1 initial + 20 fillers + 1 update + 3 post fillers + 1 recall = 26 turns
  assert.equal(turns.length, 26);
  assert.equal(turns[0].role, "initial");
  assert.equal(turns[21].role, "update");
  assert.equal(turns[25].role, "recall");
  assert.equal(turns[25].ground_truth.test_code, "NEKO-7392");
});

test("redaction strips headers, nested sensitive keys, and inline secret tokens", () => {
  const fakeAuthHeader = ["Bearer ", "sk", "-superval", "1234567890123456"].join("");
  const fakeCredHeader = ["sk", "-credval", "1234567890123456"].join("");
  const fakeKeyVal = ["sk", "-1234567890", "1234567890"].join("");
  const fakeInline = ["sk", "-abcdef1234", "5678901234"].join("");
  const fakeBearer = ["Bearer ", "abcdefghij", "klmnopqrstuvwxyz"].join("");

  const headers = redactHeaders({
    "Content-Type": "application/json",
    Authorization: fakeAuthHeader,
    "X-Model-Credential": fakeCredHeader,
    Cookie: "otakuneko_session=synthetic-cookie",
  });
  assert.equal(headers["Content-Type"], "application/json");
  assert.equal(headers.Authorization, REDACTED_MARKER);
  assert.equal(headers["X-Model-Credential"], REDACTED_MARKER);
  assert.equal(headers.Cookie, REDACTED_MARKER);

  const nested = redactValue(
    Object.fromEntries([
      ["prompt", "hello"],
      [["api", "key"].join("_"), fakeKeyVal],
      [
        "detail",
        Object.fromEntries([
          [["tok", "en"].join(""), "my-synthetic-val"],
          [["access", "token"].join("_"), "also-synthetic"],
          ["safe", "ok"],
          [["input", "tokens"].join("_"), 1200],
          [["output", "tokens"].join("_"), 300],
          [["cache_read", "tokens"].join("_"), 900],
          [["total", "tokens"].join("_"), 1500],
          [["reasoning", "tokens"].join("_"), 100],
        ]),
      ],
      ["note", `use ${fakeInline} for auth`],
    ]),
  );
  assert.equal(nested[["api", "key"].join("_")], REDACTED_MARKER);
  assert.equal(nested.detail[["tok", "en"].join("")], REDACTED_MARKER);
  assert.equal(nested.detail[["access", "token"].join("_")], REDACTED_MARKER);
  assert.equal(nested.detail.safe, "ok");
  assert.equal(nested.detail[["input", "tokens"].join("_")], 1200);
  assert.equal(nested.detail[["output", "tokens"].join("_")], 300);
  assert.equal(nested.detail[["cache_read", "tokens"].join("_")], 900);
  assert.equal(nested.detail[["total", "tokens"].join("_")], 1500);
  assert.equal(nested.detail[["reasoning", "tokens"].join("_")], 100);
  assert.ok(!nested.note.includes(fakeInline));
  assert.ok(!redactString(fakeBearer).includes("abcdefghijklmnopqrstuvwxyz"));

  // Shared non-circular references must NOT be flagged as [CIRCULAR]
  const shared = [{ kind: "model_proposed", from_operation_id: "m1" }];
  const dag = redactValue({ trajectory: [{ caused_by: shared }], tools: [{ caused_by: shared }] });
  assert.deepEqual(dag.trajectory[0].caused_by, shared);
  assert.deepEqual(dag.tools[0].caused_by, shared);

  // True cycles must still be broken cleanly
  const cyclic = { name: "root" };
  cyclic.self = cyclic;
  const safeCyclic = redactValue(cyclic);
  assert.equal(safeCyclic.self, "[CIRCULAR]");
});

test("failFast triggers on fatal browser/HTTP/chat/run/tool/timeout errors and ignores benign probes", () => {
  assert.equal(
    isBenignProbeFailure("https://localhost:3000/api/v2/agent/sessions/s1/runs/r1/inspector/export", 404),
    true,
  );
  assert.equal(
    isBenignProbeFailure("https://localhost:3000/api/v2/agent/sessions/s1/runs/r1/inspector/payloads/slot-123", 403),
    true,
  );
  assert.equal(
    isBenignProbeFailure("https://localhost:3000/api/v2/agent/sessions/s1/runs/r1/inspector/payloads/slot-123", 410),
    true,
  );
  assert.equal(
    isBenignProbeFailure("https://localhost:3000/api/v2/trial/status", 404),
    true,
  );
  assert.equal(
    isBenignProbeFailure("https://localhost:3000/api/v2/agent/sessions/s1/runs", 500),
    false,
  );

  const mNoRun = createTurnErrorMonitor();
  mNoRun.recordNoRunObserved({ session_id: null });
  assert.equal(mNoRun.hasFatalError(), true);
  assert.match(mNoRun.firstFatalReason(), /no_run_observed/);

  const m1 = createTurnErrorMonitor();
  m1.recordHttpResponse("https://localhost:3000/api/v2/agent/sessions/s1/runs/r1/inspector/export", 503, "GET");
  assert.equal(m1.hasFatalError(), false);
  m1.recordPageError(new Error("boom"));
  assert.equal(m1.hasFatalError(), true);
  assert.match(m1.firstFatalReason(), /pageerror/);

  const m2 = createTurnErrorMonitor();
  m2.recordConsoleError("Unhandled rejection");
  assert.equal(m2.hasFatalError(), true);

  const m3 = createTurnErrorMonitor();
  m3.recordHttpResponse("https://localhost:3000/api/v2/agent/sessions/s1/runs", 429, "POST");
  assert.equal(m3.hasFatalError(), true);

  const m4 = createTurnErrorMonitor();
  m4.recordChatErrorNotice("模型不可用", "provider_unavailable");
  assert.equal(m4.hasFatalError(), true);

  const m5 = createTurnErrorMonitor();
  m5.recordRunTerminalStatus("failed", "internal_error");
  assert.equal(m5.hasFatalError(), true);

  const m6 = createTurnErrorMonitor();
  m6.recordTimeout(180000, "Turn 1");
  assert.equal(m6.hasFatalError(), true);

  const m7 = createTurnErrorMonitor();
  m7.recordToolError("bangumi_search", "timeout");
  assert.equal(m7.hasFatalError(), true);

  const m8 = createTurnErrorMonitor({ allowToolErrors: true });
  m8.recordToolError("bangumi_search", "timeout");
  assert.equal(m8.hasFatalError(), false);
  assert.equal(m8.getToolErrors().length, 1);

  const m9 = createTurnErrorMonitor();
  m9.recordPolicyViolation("unexpected write");
  assert.equal(m9.hasFatalError(), false);
  assert.equal(m9.getPolicyViolations().length, 1);
});

test("judgePackager generates complete redacted offline bundle including fail-fast summary", () => {
  const tempRoot = mkdtempSync(join(tmpdir(), "otakuneko-judge-test-"));
  try {
    const rubric = loadRubric(RUBRIC_PATH);
    const dataset = loadDataset(DATASET_PATH);
    const canaryValue = ["sk", "-canaryVAL", "987654321012345"].join("");
    const makeUsage = (vals) =>
      Object.fromEntries(
        ["input", "output", "cache_read", "cache_miss", "reasoning", "total"].map((k, idx) => [
          `${k}_tokens`,
          vals[idx],
        ]),
      );
    const result = writeJudgeBundle({
      runDir: tempRoot,
      rubric,
      dataset,
      runState: {
        run_id: "20270102T120000Z",
        dataset_id: "harness-live-v1",
        base_url: "https://localhost:3000",
        status: "stopped_on_error",
        stopped_reason: `用例 02 触发 Fail-fast: HTTP 500 (${canaryValue})`,
        started_at: "2027-01-02T12:00:00Z",
        finished_at: "2027-01-02T12:01:00Z",
        planned_count: 20,
        totals: {
          ...makeUsage([1200, 450, 960, 240, 100, 1650]),
          cache_hit_rate: 80,
          spent_micro: 12500,
          trial_start_available_micro: 4210000,
          trial_end_available_micro: 4197500,
          trial_model_name: "managed_trial",
        },
        skipped: [{ id: "96", title: "同步", reason: "requires --include-sync" }],
        cases: [
          {
            id: "01",
            group: "G01",
            title: "身份认知",
            session_mode: "new",
            session_id: "sess-1",
            expected: "介绍能力边界",
            status: "ok",
            duration_ms: 1200,
            turns: [
              {
                turn_index: 0,
                role: "primary",
                prompt: "你好，你是谁？",
                approval_policy: "manual",
                run_id: "run-1",
                run_status: "succeeded",
                duration_ms: 1100,
                assistant_answer: `我是 NekoMeow 助手。`,
                inspector_available: true,
                payload_capture_status: "captured",
                trace_file: "traces/01-turn1-run-1.inspector.json",
                trajectory_summary: "model(tool_proposals, 300ms) -> tool(bangumi.search_subjects:completed, 420ms) -> model(final_answer, 200ms)",
                compaction_triggered: true,
                model_call_count: 2,
                run_usage: {
                  ...makeUsage([1200, 450, 960, 240, 100, 1650]),
                  cache_hit_rate: 80,
                },
                cost: {
                  spent_delta_micro: 12500,
                  available_before_micro: 4210000,
                  available_after_micro: 4197500,
                },
                trajectory: [
                  { seq: 1, kind: "model", label: "model(main)", execution_state: "completed", duration_ms: 300, decision_kind: "tool_proposals" },
                  { seq: 2, kind: "tool", label: "bangumi.search_subjects", execution_state: "completed", duration_ms: 420, arguments: { query: "葬送的芙莉莲" }, result: { count: 1 } },
                  { seq: 4, kind: "model", label: "model(main)", execution_state: "completed", duration_ms: 200, decision_kind: "final_answer" },
                ],
                tool_operations: [
                  {
                    operation_id: "op-tool-1",
                    name: "bangumi.search_subjects",
                    capability_id: "bangumi",
                    action_id: "search_subjects",
                    execution_state: "completed",
                    duration_ms: 420,
                    arguments: { query: "葬送的芙莉莲" },
                    result: { count: 1 },
                  },
                ],
                ui_snapshot: { rich_block_count: 0, genui_block_count: 0, rich_fallback_count: 0, genui_fallback_count: 0, settings_cards: [], has_raw_protocol: false },
                errors: [],
              },
            ],
          },
          {
            id: "02",
            group: "G01",
            title: "条目检索",
            session_mode: "continue",
            session_id: "sess-1",
            expected: "查询芙莉莲",
            status: "error",
            duration_ms: 500,
            fatal_reason: `http_error: HTTP 500 with ${canaryValue}`,
            turns: [],
          },
        ],
      },
    });

    assert.ok(existsSync(result.promptPath));
    assert.ok(existsSync(result.bundleMdPath));
    assert.ok(existsSync(result.bundleJsonPath));
    assert.ok(existsSync(result.summaryPath));
    assert.equal(result.chunkFiles.length, 1);

    const promptContent = readFileSync(result.promptPath, "utf8");
    const bundleContent = readFileSync(result.bundleMdPath, "utf8");
    const jsonContent = readFileSync(result.bundleJsonPath, "utf8");
    const summaryContent = readFileSync(result.summaryPath, "utf8");
    const chunkContent = readFileSync(result.chunkFiles[0], "utf8");

    for (const content of [promptContent, bundleContent, jsonContent, summaryContent, chunkContent]) {
      assert.ok(!content.includes(canaryValue), "Canary value must be redacted everywhere");
    }
    assert.ok(promptContent.includes("总分 100 分"));
    assert.ok(promptContent.includes("false_success_claim"));
    assert.ok(bundleContent.includes("我是 NekoMeow 助手。"));
    assert.ok(bundleContent.includes("调用路径（Execution Trajectory）"));
    assert.ok(bundleContent.includes("compaction_triggered=true"));
    assert.ok(bundleContent.includes("in=1200, out=450, cache_read=960 (命中 80%)"));
    assert.ok(bundleContent.includes("cost=+¥0.0125"));
    assert.ok(summaryContent.includes("Token 与额度消耗汇总"));
    assert.ok(summaryContent.includes("¥0.0125"));
    assert.ok(summaryContent.includes("¥4.20") || summaryContent.includes("¥4.19"));
    assert.ok(bundleContent.includes("traces/01-turn1-run-1.inspector.json"));
    assert.ok(bundleContent.includes("bangumi.search_subjects"));
    assert.ok(bundleContent.includes("葬送的芙莉莲"));
    assert.ok(promptContent.includes("工具调用路径（Trajectory）"));
    assert.ok(summaryContent.includes("--resume 20270102T120000Z"));
    assert.ok(chunkContent.includes("G01"));
  } finally {
    rmSync(tempRoot, { recursive: true, force: true });
  }
});

test("summarizeInspectorExport maps real trace-v1 fields, builds trajectory, and ignores rejected approval as tool error", () => {
  const makeUsage = (vals) =>
    Object.fromEntries(
      ["input", "output", "cache_read", "cache_miss", "reasoning", "total"].map((k, idx) => [
        `${k}_tokens`,
        vals[idx],
      ]),
    );
  const inspectorExport = {
    health: { phase: "ok" },
    operations: [
      {
        operation_id: "op-model-2",
        kind: "model",
        role: { role: "main" },
        execution_state: "completed",
        timing: { duration_ms: 210, start_at: "2027-01-02T00:00:04Z" },
        evidence: [{ source: "journal_event", sequence: 8 }],
        facts: {
          call_kind: "main",
          decision_kind: "final_answer",
          usage: makeUsage([300, 80, 240, 60, 20, 380]),
        },
      },
      {
        operation_id: "op-tool-reject",
        kind: "tool",
        ids: { invocation_id: "inv-2", capability_id: "library", action_id: "remove_item", model_call_id: "mc-1" },
        execution_state: "rejected",
        timing: { duration_ms: 15, start_at: "2027-01-02T00:00:03Z" },
        safe_code: "approval_rejected",
        evidence: [{ source: "journal_event", sequence: 6 }],
        facts: { status: "rejected" },
      },
      {
        operation_id: "op-tool-ok",
        kind: "tool",
        ids: { invocation_id: "inv-1", capability_id: "bangumi", action_id: "search_subjects", model_call_id: "mc-1" },
        execution_state: "completed",
        timing: { duration_ms: 420, start_at: "2027-01-02T00:00:01Z" },
        evidence: [{ source: "journal_event", sequence: 2 }],
        facts: { latency_ms: 420, status: "succeeded" },
      },
      {
        operation_id: "op-tool-fail",
        kind: "tool",
        ids: { invocation_id: "inv-3", capability_id: "tmdb", action_id: "search_tv" },
        execution_state: "failed",
        timing: { duration_ms: 800, start_at: "2027-01-02T00:00:03.5Z" },
        safe_code: "upstream_timeout",
        evidence: [{ source: "journal_event", sequence: 7 }],
      },
      {
        operation_id: "op-approval",
        kind: "approval_wait",
        execution_state: "resolved",
        timing: { duration_ms: 1500, start_at: "2027-01-02T00:00:02Z" },
        evidence: [{ source: "journal_event", sequence: 4 }],
      },
      {
        operation_id: "op-compact",
        kind: "compaction",
        execution_state: "completed",
        timing: { duration_ms: 90, start_at: "2027-01-02T00:00:02.5Z" },
        evidence: [{ source: "journal_event", sequence: 5 }],
      },
      {
        operation_id: "op-model-1",
        kind: "model",
        role: { role: "main" },
        execution_state: "completed",
        timing: { duration_ms: 300, start_at: "2027-01-02T00:00:00Z" },
        evidence: [{ source: "journal_event", sequence: 1 }],
        facts: {
          call_kind: "main",
          finish_reason: "tool_calls",
          decision_kind: "tool_proposals",
          usage: makeUsage([200, 40, 160, 40, 10, 240]),
        },
      },
    ],
    relations: [
      { kind: "model_proposed", from_operation_id: "op-model-1", to_operation_id: "op-tool-ok" },
      { kind: "requested_wait", from_operation_id: "op-tool-reject", to_operation_id: "op-approval" },
    ],
  };

  const toolPayloads = {
    "op-tool-ok": {
      arguments: { keyword: "孤独摇滚" },
      result: { total: 1 },
    },
    "op-tool-reject": {
      arguments: { item_id: "item-42" },
    },
  };

  const summary = summarizeInspectorExport(inspectorExport, toolPayloads);
  assert.equal(summary.model_call_count, 2);
  assert.equal(summary.compaction_triggered, true);
  assert.deepEqual(summary.run_usage, {
    ...makeUsage([500, 120, 400, 100, 30, 620]),
    cache_hit_rate: 80,
  });

  assert.deepEqual(
    summary.tool_operations.map((t) => t.name),
    ["bangumi.search_subjects", "library.remove_item", "tmdb.search_tv"],
  );
  assert.deepEqual(summary.tool_operations[0].arguments, { keyword: "孤独摇滚" });
  assert.deepEqual(summary.tool_operations[0].result, { total: 1 });
  assert.deepEqual(summary.tool_operations[0].caused_by, [
    { kind: "model_proposed", from_operation_id: "op-model-1" },
  ]);

  // Only real failure (tmdb.search_tv) should be in tool_errors; intentional approval rejection must not.
  assert.deepEqual(
    summary.tool_errors.map((t) => t.name),
    ["tmdb.search_tv"],
  );

  assert.equal(summary.trajectory.length, 7);
  assert.ok(summary.trajectory_summary.includes("model(tool_proposals, 300ms)"));
  assert.ok(summary.trajectory_summary.includes("tool(bangumi.search_subjects:completed, 420ms)"));
  assert.ok(summary.trajectory_summary.includes("approval_wait(resolved, 1500ms)"));
  assert.ok(summary.trajectory_summary.includes("compaction(completed, 90ms)"));
  assert.ok(summary.trajectory_summary.includes("tool(library.remove_item:rejected:approval_rejected, 15ms)"));
  assert.ok(summary.trajectory_summary.includes("tool(tmdb.search_tv:failed:upstream_timeout, 800ms)"));
  assert.ok(summary.trajectory_summary.endsWith("model(final_answer, 210ms)"));
});

test("CLI list and dry-run execute cleanly offline", () => {
  const listOut = execFileSync(process.execPath, [CLI_PATH, "list"], { encoding: "utf8" });
  assert.ok(listOut.includes("harness-live-v1"));
  assert.ok(listOut.includes("G01"));
  assert.ok(listOut.includes("G11"));

  const quickDry = execFileSync(process.execPath, [CLI_PATH, "run", "--dry-run", "--group", "quick"], {
    encoding: "utf8",
  });
  assert.ok(quickDry.includes("计划执行=20 条"));

  const allDry = execFileSync(process.execPath, [CLI_PATH, "run", "--dry-run", "--group", "all"], {
    encoding: "utf8",
  });
  assert.ok(allDry.includes("跳过=1 条"));
  assert.ok(allDry.includes("requires --include-sync"));
});
