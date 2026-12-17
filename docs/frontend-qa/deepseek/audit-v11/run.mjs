// Reuse the same isolated Vitest harness without modifying the original probe.
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
const cwd = join(process.cwd(), "frontend"),
  tmp = join(cwd, ".tmp");
mkdirSync(tmp, { recursive: true });
const dir = mkdtempSync(join(tmp, "audit-v11-"));
const cfg = join(dir, "vitest.config.ts");
copyFileSync(
  new URL("./genui.test.tsx", import.meta.url),
  join(dir, "genui.test.tsx"),
);
writeFileSync(
  cfg,
  `import base from '../../lab/genui/vitest.config'
export default {...base,root:__dirname,test:{...base.test,include:['genui.test.tsx'],setupFiles:['../../lab/genui/tests/setup.ts']}}`,
);
const test = spawnSync(
  process.execPath,
  [
    "node_modules/vitest/vitest.mjs",
    "run",
    "--config",
    cfg,
    "--reporter=verbose",
  ],
  {
    cwd,
    stdio: "inherit",
    env: { ...process.env, TEMP: tmp, TMP: tmp, TMPDIR: tmp },
  },
);
if (test.error) throw test.error;
process.exitCode = test.status ?? 1;
