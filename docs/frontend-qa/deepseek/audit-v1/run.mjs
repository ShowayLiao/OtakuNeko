import { spawnSync } from "node:child_process";
import {
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  writeFileSync,
  existsSync,
} from "node:fs";
import { join } from "node:path";
const cwd = join(process.cwd(), "frontend");
if (!existsSync(join(cwd, "lab/genui/vitest.config.ts")))
  throw new Error("Run at repository root");
const tmp = join(cwd, ".tmp");
mkdirSync(tmp, { recursive: true });
const dir = mkdtempSync(join(tmp, "audit-v1-"));
copyFileSync(
  new URL("./genui.test.tsx", import.meta.url),
  join(dir, "genui.test.tsx"),
);
const cfg = join(dir, "vitest.config.ts");
writeFileSync(
  cfg,
  `import base from '../../lab/genui/vitest.config'
export default {...base,root:__dirname,test:{...base.test,include:['genui.test.tsx'],setupFiles:['../../lab/genui/tests/setup.ts']}}`,
);
const p = spawnSync(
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
if (p.error) throw p.error;
process.exitCode = p.status ?? 1;
