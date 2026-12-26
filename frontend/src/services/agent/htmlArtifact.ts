import type { AgentRunStatus, TranscriptEntry } from "./client";

export const HTML_ARTIFACT = { spec_version: 1, kit_version: "1.0" } as const;

export type ArtifactMetadata = typeof HTML_ARTIFACT &
  (
    | { status: "none" | "invalid" }
    | {
        status: "ready";
        title: string;
        mode: "kit" | "free";
        first_line: number;
        last_line: number;
      }
  );

/** Accept committed transcript rows only. The source remains untrusted and sandbox-only. */
export function readHtmlArtifact(
  row: TranscriptEntry,
  run: Pick<AgentRunStatus, "run_id" | "status">,
) {
  const meta = row.html_artifact;
  if (
    run.status !== "succeeded" ||
    !run.run_id ||
    run.run_id !== row.run_id ||
    row.role !== "assistant" ||
    !row.entry_id ||
    !row.source_version ||
    row.genui?.spec_version !== 2 ||
    meta?.status !== "ready" ||
    meta.spec_version !== HTML_ARTIFACT.spec_version ||
    meta.kit_version !== HTML_ARTIFACT.kit_version ||
    typeof row.content !== "string"
  )
    return null;
  const { title, mode, first_line: start, last_line: end } = meta;
  if (
    (mode !== "kit" && mode !== "free") ||
    typeof title !== "string" ||
    !title ||
    title !== title.trim() ||
    [...title].length > 80 ||
    /[<>\x60\r\n]/.test(title) ||
    !Number.isSafeInteger(start) ||
    !Number.isSafeInteger(end) ||
    start < 2 ||
    end < start
  )
    return null;

  const lines = row.content.split("\n").map((line) => line.replace(/\r$/, ""));
  const fence = "\x60".repeat(4);
  if (
    lines[start - 2] !== fence + "otaku-artifact-v1 " + mode + " " + title ||
    lines[end] !== fence
  )
    return null;
  const source = lines.slice(start - 1, end).join("\n");
  if (
    !source.trim() ||
    source.length > 131072 ||
    source.includes("\0") ||
    source.includes("\r")
  )
    return null;
  return {
    entryId: row.entry_id,
    revision: row.source_version,
    title,
    mode,
    source,
  };
}
