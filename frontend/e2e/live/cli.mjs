import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { loadDataset } from "./dataset.mjs";
import { repackRunBundle, runLiveEvaluation } from "./runner.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const DEFAULT_REPO_ROOT = resolve(__dirname, "../../..");

function printHelp() {
  console.log(`OtakuNeko Harness Live Frontend Evaluation Runner

用法:
  node frontend/e2e/live/cli.mjs [run] [选项]
  node frontend/e2e/live/cli.mjs list
  node frontend/e2e/live/cli.mjs pack --run-id <run_id> | --run-dir <path>

常用选项:
  --base-url <url>             前端地址（默认 https://localhost:3000）
  --group <groups>             分组或别名（quick / full / stress / all / G01,G02）
  --cases <ids>                指定用例编号（逗号分隔，如 01,02,97）
  --from <id>                  起始编号（含）
  --to <id>                    结束编号（含）
  --resume <run_id>            从上次中断/报错的运行继续跑未完成用例
  --permission-mode <mode>     manual | auto | full_access（默认 manual）
  --turn-timeout-sec <n>       单轮超时秒数（默认 180）
  --turn-delay-ms <ms>         轮间冷却毫秒（默认 2500，降低 429 限流）
  --slow-mo <ms>               浏览器操作慢放毫秒（默认 150）
  --manual-approval            manual 审批弹框改为人工点击（默认自动点同意，AskUser 默认选第1项）
  --long-context-fillers <n>   用例 100 填充对话轮数（默认 20）
  --include-sync               包含用例 96（Bangumi 收藏同步，默认跳过）
  --no-fail-fast               禁用遇错即停（默认开启）
  --allow-tool-errors          工具调用报错时不触发停机（默认触发停机）
  --fail-on-policy-violation   禁止写入轮次触发审批时立即停机
  --no-keep-open-on-error      报错后不暂停等待回车，直接关闭浏览器
  --headless                   无头模式（默认有头可见浏览器）
  --screenshot-all             每个用例都截图（默认仅 GenUI/设置卡片/报错截图）
  --profile-dir <path>         持久化浏览器登录态目录
  --chromium-path <path>       自定义 Chromium 可执行文件路径
  --dry-run                    仅打印执行计划，不启动浏览器
  --help, -h                   显示帮助
`);
}

function parseArgs(argv) {
  const args = [...argv];
  let command = "run";
  if (args[0] && !args[0].startsWith("-")) {
    command = args.shift();
  }

  /** @type {any} */
  const opts = {
    command,
    repoRoot: DEFAULT_REPO_ROOT,
    baseUrl: "https://localhost:3000",
    group: "all",
    cases: undefined,
    from: undefined,
    to: undefined,
    resume: undefined,
    runId: undefined,
    runDir: undefined,
    permissionMode: "manual",
    turnTimeoutSec: 180,
    turnDelayMs: 2500,
    slowMo: 150,
    autoApprove: true,
    longContextFillers: 20,
    includeSync: false,
    failFast: true,
    allowToolErrors: false,
    failOnPolicyViolation: false,
    keepOpenOnError: true,
    headless: false,
    screenshotAll: false,
    profileDir: undefined,
    chromiumExecutablePath: undefined,
    dryRun: false,
    help: false,
  };

  while (args.length > 0) {
    const flag = args.shift();
    if (flag === "--help" || flag === "-h") {
      opts.help = true;
    } else if (flag === "--base-url") {
      opts.baseUrl = args.shift();
    } else if (flag === "--group") {
      opts.group = args.shift();
    } else if (flag === "--cases") {
      opts.cases = args.shift();
    } else if (flag === "--from") {
      opts.from = args.shift();
    } else if (flag === "--to") {
      opts.to = args.shift();
    } else if (flag === "--resume") {
      opts.resume = args.shift();
    } else if (flag === "--run-id") {
      opts.runId = args.shift();
    } else if (flag === "--run-dir") {
      opts.runDir = args.shift();
    } else if (flag === "--permission-mode") {
      opts.permissionMode = args.shift();
    } else if (flag === "--turn-timeout-sec") {
      opts.turnTimeoutSec = Number(args.shift());
    } else if (flag === "--turn-delay-ms") {
      opts.turnDelayMs = Number(args.shift());
    } else if (flag === "--slow-mo") {
      opts.slowMo = Number(args.shift());
    } else if (flag === "--manual-approval") {
      opts.autoApprove = false;
    } else if (flag === "--long-context-fillers") {
      opts.longContextFillers = Number(args.shift());
    } else if (flag === "--include-sync") {
      opts.includeSync = true;
    } else if (flag === "--no-fail-fast") {
      opts.failFast = false;
    } else if (flag === "--allow-tool-errors") {
      opts.allowToolErrors = true;
    } else if (flag === "--fail-on-policy-violation") {
      opts.failOnPolicyViolation = true;
    } else if (flag === "--no-keep-open-on-error") {
      opts.keepOpenOnError = false;
    } else if (flag === "--headless") {
      opts.headless = true;
    } else if (flag === "--screenshot-all") {
      opts.screenshotAll = true;
    } else if (flag === "--profile-dir") {
      opts.profileDir = args.shift();
    } else if (flag === "--chromium-path") {
      opts.chromiumExecutablePath = args.shift();
    } else if (flag === "--dry-run") {
      opts.dryRun = true;
    } else {
      throw new Error(`未知参数: ${flag}`);
    }
  }

  return opts;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    printHelp();
    return;
  }

  if (opts.command === "list") {
    const dataset = loadDataset(resolve(opts.repoRoot, "benchmarks", "harness-live-v1", "dataset.json"));
    console.log(`数据集：${dataset.dataset_id}（共 ${dataset.cases.length} 条用例）`);
    for (const group of dataset.groups) {
      console.log(`  ${group.id}  ${group.name} (${group.case_ids.length} 条) — ${group.description}`);
    }
    console.log(`别名：${Object.entries(dataset.aliases).map(([k, v]) => `${k}=[${v.join(",")}]`).join("  ")}`);
    return;
  }

  if (opts.command === "pack") {
    if (!opts.runDir && !opts.runId) {
      throw new Error("pack 命令需要指定 --run-id 或 --run-dir");
    }
    const bundle = repackRunBundle({
      repoRoot: opts.repoRoot,
      runDir: opts.runDir,
      runId: opts.runId,
    });
    console.log(`已重新生成离线 LLM Judge 包：`);
    console.log(`  提示词：${bundle.promptPath}`);
    console.log(`  证据包：${bundle.bundleMdPath}`);
    console.log(`  分组切片：${bundle.chunkFiles.length} 个`);
    return;
  }

  if (opts.command !== "run") {
    throw new Error(`未知命令: ${opts.command}`);
  }

  const result = await runLiveEvaluation(opts);
  if (result.dry_run) {
    console.log(`[DRY-RUN] 数据集=${result.dataset_id} | 计划执行=${result.selected.length} 条 | 跳过=${result.skipped.length} 条`);
    for (const item of result.selected) {
      console.log(`  - ${item.id} [${item.group}] ${item.title} (session=${item.session_mode}, policy=${item.approval_policy}, turns=${item.turn_count})`);
    }
    if (result.skipped.length > 0) {
      console.log("跳过列表：");
      for (const s of result.skipped) {
        console.log(`  * ${s.id} ${s.title} — ${s.reason}`);
      }
    }
    return;
  }

  if (result.status !== "completed") {
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(`[ERROR] ${err instanceof Error ? err.message : String(err)}`);
  process.exitCode = 1;
});
