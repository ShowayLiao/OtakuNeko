import { execFileSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import type { TranscriptEntry } from "./client";
import { HTML_ARTIFACT, readHtmlArtifact } from "./htmlArtifact";

const run = { run_id: "r", status: "succeeded" };
const fence = "\x60".repeat(4);
const source = "<b>0</b>\n<script>let n=0</script>";
const meta = {
  ...HTML_ARTIFACT,
  status: "ready",
  title: "测试",
  mode: "kit",
  first_line: 3,
  last_line: 4,
} as const;
const row: TranscriptEntry = {
  content: [
    "前言",
    fence + "otaku-artifact-v1 kit 测试",
    source,
    fence,
    "结尾",
  ].join("\n"),
  entry_id: "e",
  run_id: "r",
  turn_id: "t",
  attempt_no: 1,
  source_version: "v",
  role: "assistant",
  genui: { spec_version: 2 },
  html_artifact: meta,
};

describe("HTML Artifact", () => {
  it("keeps the backend index in sync with the UI Kit", () => {
    execFileSync(process.execPath, [
      "lab/neko-protocol/sync-kit.mjs",
      "--check",
    ]);
  });
  it("only extracts the specified body and revision", () => {
    for (const content of [row.content, row.content.replaceAll("\n", "\r\n")]) {
      expect(readHtmlArtifact({ ...row, content }, run)).toEqual({
        entryId: "e",
        revision: "v",
        title: "测试",
        mode: "kit",
        source,
      });
    }
  });
  it("rejects stale runs, unsupported metadata, partial or unnegotiated rows", () => {
    for (const status of ["running", "cancelled", "failed"]) {
      expect(readHtmlArtifact(row, { ...run, status })).toBeNull();
    }
    expect(readHtmlArtifact(row, { ...run, run_id: "old" })).toBeNull();
    for (const change of [
      { role: "user" },
      { source_version: null },
      { genui: undefined },
      { html_artifact: undefined },
      { content: row.content.replace(source, "a".repeat(131072) + "\nb") },
      { content: row.content.split("\n").slice(0, 4).join("\n") },
      ...[
        { status: "invalid" },
        { spec_version: 2 },
        { kit_version: "2" },
        { first_line: 2 },
        { last_line: 3 },
        { mode: "free" },
        { title: "伪造" },
      ].map((part) => ({ html_artifact: { ...meta, ...part } })),
    ]) {
      expect(
        readHtmlArtifact({ ...row, ...change } as TranscriptEntry, run),
      ).toBeNull();
    }
  });
});
