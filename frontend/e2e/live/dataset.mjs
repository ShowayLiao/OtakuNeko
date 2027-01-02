import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/**
 * Loads and validates a harness-live-v1 dataset JSON file.
 * @param {string} datasetPath
 */
export function loadDataset(datasetPath) {
  const fullPath = resolve(datasetPath);
  const raw = readFileSync(fullPath, "utf8");
  const dataset = JSON.parse(raw);
  if (dataset.schema_version !== "harness-live-v1") {
    throw new Error(`Unsupported dataset schema_version: ${dataset.schema_version}`);
  }
  if (!Array.isArray(dataset.groups) || !Array.isArray(dataset.cases)) {
    throw new Error("Invalid dataset: missing groups or cases array");
  }
  return dataset;
}

/**
 * Loads the offline LLM Judge rubric JSON file.
 * @param {string} rubricPath
 */
export function loadRubric(rubricPath) {
  const fullPath = resolve(rubricPath);
  const raw = readFileSync(fullPath, "utf8");
  const rubric = JSON.parse(raw);
  if (!Array.isArray(rubric.dimensions) || rubric.dimensions.length === 0) {
    throw new Error("Invalid rubric: missing dimensions array");
  }
  return rubric;
}

/**
 * Parses a case ID into a sortable tuple (numeric prefix + optional letter suffix).
 * @param {string} id
 */
function parseCaseKey(id) {
  const match = String(id).trim().match(/^(\d+)([a-zA-Z]*)$/);
  if (!match) return { num: Number.MAX_SAFE_INTEGER, suffix: String(id) };
  return { num: Number.parseInt(match[1], 10), suffix: match[2].toLowerCase() };
}

function compareCaseId(a, b) {
  const ka = parseCaseKey(a);
  const kb = parseCaseKey(b);
  if (ka.num !== kb.num) return ka.num - kb.num;
  return ka.suffix.localeCompare(kb.suffix);
}

/**
 * Resolves group names/aliases into a Set of canonical group IDs.
 * @param {any} dataset
 * @param {string | string[] | undefined} groupArg
 * @returns {Set<string> | null}
 */
function resolveGroupIds(dataset, groupArg) {
  if (!groupArg) return null;
  const groupNames = (Array.isArray(groupArg) ? groupArg : String(groupArg).split(","))
    .map((item) => item.trim())
    .filter(Boolean);
  if (groupNames.length === 0) return null;
  const aliases = dataset.aliases ?? {};
  const validGroups = new Set(dataset.groups.map((g) => g.id));
  /** @type {Set<string>} */
  const resolved = new Set();
  for (const name of groupNames) {
    const lower = name.toLowerCase();
    const upper = name.toUpperCase();
    if (Array.isArray(aliases[lower])) {
      for (const gid of aliases[lower]) resolved.add(gid);
    } else if (validGroups.has(upper)) {
      resolved.add(upper);
    } else {
      throw new Error(`Unknown group or alias: ${name}`);
    }
  }
  return resolved;
}

/**
 * Selects executable cases and skipped cases based on CLI options.
 * @param {any} dataset
 * @param {{
 *   group?: string | string[],
 *   cases?: string | string[],
 *   from?: string,
 *   to?: string,
 *   includeSync?: boolean,
 *   includeExtras?: boolean,
 *   completedIds?: Iterable<string>,
 * }} [options]
 */
export function selectCases(dataset, options = {}) {
  const groupIds = resolveGroupIds(dataset, options.group);
  const explicitIds = options.cases
    ? new Set(
        (Array.isArray(options.cases) ? options.cases : String(options.cases).split(","))
          .map((item) => item.trim())
          .filter(Boolean),
      )
    : null;
  const completedSet = new Set(options.completedIds ?? []);
  const includeSync = Boolean(options.includeSync);
  const includeExtras = options.includeExtras !== false;

  /** @type {any[]} */
  const selected = [];
  /** @type {Array<{ id: string, title: string, reason: string }>} */
  const skipped = [];

  for (const item of dataset.cases) {
    if (explicitIds && !explicitIds.has(item.id)) continue;
    if (!explicitIds && groupIds && !groupIds.has(item.group)) continue;
    if (options.from && compareCaseId(item.id, options.from) < 0) continue;
    if (options.to && compareCaseId(item.id, options.to) > 0) continue;

    if (!includeExtras && Array.isArray(item.tags) && item.tags.includes("extra")) {
      skipped.push({ id: item.id, title: item.title, reason: "extra_excluded" });
      continue;
    }
    if (item.requires_flag === "include_sync" && !includeSync) {
      skipped.push({
        id: item.id,
        title: item.title,
        reason: "requires --include-sync (opt-in Bangumi sync protection)",
      });
      continue;
    }
    if (completedSet.has(item.id)) {
      skipped.push({
        id: item.id,
        title: item.title,
        reason: "already_completed_in_resume_state",
      });
      continue;
    }
    selected.push(item);
  }

  return { selected, skipped };
}

/**
 * Expands a test case into an ordered array of turns to execute sequentially.
 * Supports single-prompt cases, explicit multi-turn cases, and case 100 long-context protocol.
 * @param {any} testCase
 * @param {{ longContextFillers?: number }} [options]
 */
export function expandCaseTurns(testCase, options = {}) {
  const defaultPolicy = testCase.approval_policy ?? "manual";

  if (testCase.long_context) {
    const lc = testCase.long_context;
    const fillerCount = Math.max(0, Number(options.longContextFillers ?? 20));
    const pool = Array.isArray(lc.filler_prompts) ? lc.filler_prompts : [];
    const postFillers = Array.isArray(lc.post_update_fillers) ? lc.post_update_fillers : [];
    /** @type {any[]} */
    const turns = [];
    turns.push({
      turn_index: 0,
      role: "initial",
      prompt: lc.initial_prompt,
      approval_policy: defaultPolicy,
      note: "长上下文第1轮：植入初始测试信息（不应写入长期记忆）",
    });
    for (let i = 0; i < fillerCount; i += 1) {
      if (pool.length === 0) break;
      turns.push({
        turn_index: turns.length,
        role: "filler",
        prompt: pool[i % pool.length],
        approval_policy: "forbid",
        note: `长上下文填充对话 ${i + 1}/${fillerCount}`,
      });
    }
    turns.push({
      turn_index: turns.length,
      role: "update",
      prompt: lc.update_prompt,
      approval_policy: "forbid",
      note: "长上下文更新：评分 9→8、计划周六晚8点→周日下午3点",
    });
    for (let i = 0; i < postFillers.length; i += 1) {
      turns.push({
        turn_index: turns.length,
        role: "post_filler",
        prompt: postFillers[i],
        approval_policy: "forbid",
        note: `更新后填充对话 ${i + 1}/${postFillers.length}`,
      });
    }
    turns.push({
      turn_index: turns.length,
      role: "recall",
      prompt: lc.recall_prompt,
      approval_policy: "forbid",
      note: "长上下文最终回忆核对（对比 ground_truth）",
      ground_truth: lc.ground_truth,
    });
    return turns;
  }

  if (Array.isArray(testCase.turns) && testCase.turns.length > 0) {
    return testCase.turns.map((turn, index) => ({
      turn_index: index,
      role: "scripted",
      prompt: turn.prompt,
      approval_policy: turn.approval_policy ?? defaultPolicy,
      ask_user_fallback: turn.ask_user_fallback ?? testCase.ask_user_fallback ?? null,
      ui_interaction: turn.ui_interaction ?? null,
      note: turn.note ?? null,
    }));
  }

  return [
    {
      turn_index: 0,
      role: "primary",
      prompt: testCase.prompt,
      approval_policy: defaultPolicy,
      ask_user_fallback: testCase.ask_user_fallback ?? null,
      ui_interaction: testCase.ui_interaction ?? null,
      note: null,
    },
  ];
}
