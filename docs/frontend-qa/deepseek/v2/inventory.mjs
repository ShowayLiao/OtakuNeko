// Run from repository root. Read only. The initial snapshot belongs to review.mjs.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

const baseline = "frontend/.artifacts/review-genui-v2";
const manifest = JSON.parse(readFileSync(join(baseline, "before.json"), "utf8"));
const live = execFileSync("git", ["ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "frontend/src"], { encoding: "utf8" }).split("\0");
const include = (path) => path.startsWith("frontend/src/") &&
  /\.(?:tsx?|jsx?|css|mjs)$/.test(path) &&
  !/(?:^|\/)(?:__tests__|__mocks__|tests?|fixtures?)\/|\.(?:test|spec|fixtures?|stories|d)\./i.test(path);
const digest = (text) => createHash("sha256").update(text).digest("hex");
function inventory(before) {
  const root = before ? join(baseline, "before") : ".";
  const files = [], windows = new Map();
  const paths = [...new Set(before ? Object.keys(manifest) : live)].filter(include).sort();
  for (const path of paths) {
    const file = join(root, path);
    if (!before && !existsSync(file)) continue;
    const data = readFileSync(file);
    if (before && digest(data) !== manifest[path]) throw new Error("Baseline hash mismatch " + path);
    const source = data.toString("utf8").replace(/\r\n?/g, "\n");
    const lines = source.split("\n");
    if (lines.at(-1) === "") lines.pop();
    const styles = /\.(?:css|jsx|tsx)$/.test(path);
    files.push({
      path, lines: lines.length,
      colorLiterals: styles ? (source.match(/#(?:[\da-f]{8}|[\da-f]{6}|[\da-f]{4}|[\da-f]{3})\b|\b(?:rgba?|hsla?|oklch)\(/gi) ?? []).length : 0,
      durationLiterals: styles ? (source.match(/(?:\b\d+(?:\.\d+)?|\.\d+)(?:ms|s)\b/g) ?? []).length : 0,
      reducedMotion: styles && /prefers-reduced-motion/.test(source) ? 1 : 0
    });
    if (!styles) continue;
    // Hints only. Count unique normalized ten-line windows present in different files.
    const rows = [];
    lines.forEach((line,i) => {
      const s = line.trim().replace(/\s+/g, " ");
      if (s.length >= 5 && !/^(?:\/\/|\/\*|\*|import\b)/.test(s)) rows.push([i+1,s]);
    });
    for (let i=0;i+10<=rows.length;i++) {
      const key = digest(rows.slice(i,i+10).map(r=>r[1]).join("\n"));
      if (!windows.has(key)) windows.set(key,new Map());
      const group = windows.get(key);
      if (!group.has(path)) group.set(path, rows[i][0]);
    }
  }
  const pairs = new Map();
  let repeated = 0, excludingBaseCheck = 0;
  for (const group of windows.values()) {
    if (group.size < 2) continue;
    repeated++;
    if ([...group.keys()].filter(path=>path!=="frontend/src/components/chat/ChatInputBaseCheck.tsx").length >= 2) excludingBaseCheck++;
    const matches = [...group];
    for (let i=0;i<matches.length;i++) for (let j=i+1;j<matches.length;j++) {
      const [a,x] = matches[i], [b,y] = matches[j], key = a+"|"+b;
      if (!pairs.has(key)) pairs.set(key,{a,x,b,y,shared:0});
      pairs.get(key).shared++;
    }
  }
  const sum = key => files.reduce((n,f)=>n+f[key],0);
  const ranked = files.filter(f=>/\.[jt]sx$/.test(f.path)).sort((a,b)=>b.lines-a.lines);
  return {files:files.length,lines:sum("lines"),tsxJsxOver800:ranked.filter(f=>f.lines>800).length,
    colorLiterals:sum("colorLiterals"),durationLiterals:sum("durationLiterals"),
    reducedMotionFiles:sum("reducedMotion"), repeatedWindows:repeated, excludingBaseCheck,
    largest:ranked.slice(0,12).map(f=>[f.path,f.lines]),
    similarPairs:[...pairs.values()].sort((a,b)=>b.shared-a.shared).slice(0,12)};
}
const before=inventory(true),current=inventory(false);
const delta=Object.fromEntries(Object.keys(before).filter(k=>typeof before[k]==="number").map(k=>[k,current[k]-before[k]]));
console.log(JSON.stringify({before,current,delta},null,2));
