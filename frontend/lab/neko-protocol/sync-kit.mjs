import { readFileSync, writeFileSync } from "node:fs";
import {
  summary,
  version,
  modules,
  help,
} from "../../src/features/Artifacts/ui-kit/manifest.mjs";

const target = new URL(
  "../../../backend/src/harness_core/contracts/artifact_kit.json",
  import.meta.url,
);
const kit =
  JSON.stringify(
    {
      version,
      summary: summary.replace(/按需查 [^。]+。/, ""),
      modules: Object.fromEntries(
        Object.keys(modules).map((key) => [key, help(key)]),
      ),
    },
    null,
    2,
  ) + "\n";
if (process.argv.includes("--check")) {
  if (readFileSync(target, "utf8").replaceAll("\r\n", "\n") !== kit)
    throw new Error(
      "Run node lab/neko-protocol/sync-kit.mjs to update the Kit index",
    );
} else {
  writeFileSync(target, kit);
}
