// Counts references in an already generated production homepage. No requests.
import { readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { join } from "node:path";
const dir = process.argv[2] ?? "frontend/.next";
const html = readFileSync(join(dir, "server/app/index.html"), "utf8");
const raw = readFileSync(
  join(dir, "server/app/page_client-reference-manifest.js"),
  "utf8",
);
const mods = JSON.parse(
  raw.slice(
    raw.lastIndexOf("{", raw.indexOf('"moduleLoading"')),
    raw.lastIndexOf("}") + 1,
  ),
).clientModules;
const sample = new Set(
  Object.values(mods)
    .filter((o) => !o.async)
    .flatMap((o) => o.chunks ?? [])
    .map((p) => p.replace(/^\/_next\//, "")),
);
const all = new Set(),
  modern = new Set();
for (const tag of html.match(/<script\b[^>]+>/gi) ?? []) {
  const path = tag.match(
    /\bsrc="\/_next\/(static\/chunks\/[\w.-]+\.js)(?:\?[^"]*)?"/i,
  )?.[1];
  if (!path) continue;
  all.add(path);
  if (!/\bnomodule\b/i.test(tag)) modern.add(path);
}
if (!all.size) throw new Error("No matching scripts, inspect the HTML format");
for (const [label, files] of Object.entries({ sample, all, modern })) {
  let raw = 0,
    gz = 0;
  for (const f of files) {
    const b = readFileSync(join(dir, f));
    raw += b.length;
    gz += gzipSync(b).length;
  }
  console.log(
    label,
    files.size,
    "raw KiB",
    (raw / 1024).toFixed(1),
    "gzip KiB",
    (gz / 1024).toFixed(1),
  );
}
