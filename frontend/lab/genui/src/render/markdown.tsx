/**
 * Safe text renderer for assistant prose in the lab.
 *
 * Renders plain text and fenced code blocks. It never parses the text as a
 * declarative-UI command: a JSON blob inside a markdown code fence stays a
 * literal code block, which is exactly the boundary the F6 contract requires.
 */

import type { ReactNode } from "react";

interface Segment {
  kind: "text" | "code";
  language?: string;
  content: string;
}

const FENCE = /```([A-Za-z0-9_+-]*)[ \t]*\r?\n?([\s\S]*?)```/g;

export function parseTextSegments(text: string): Segment[] {
  const segments: Segment[] = [];
  let cursor = 0;
  for (const match of text.matchAll(FENCE)) {
    const index = match.index ?? 0;
    if (index > cursor) {
      segments.push({ kind: "text", content: text.slice(cursor, index) });
    }
    segments.push({
      kind: "code",
      language: match[1] || undefined,
      content: match[2] ?? "",
    });
    cursor = index + match[0].length;
  }
  if (cursor < text.length) segments.push({ kind: "text", content: text.slice(cursor) });
  return segments.length > 0 ? segments : [{ kind: "text", content: text }];
}

export function MarkdownText({ text }: { text: string }): ReactNode {
  const segments = parseTextSegments(text);
  return (
    <>
      {segments.map((segment, index) => {
        if (segment.kind === "code") {
          return (
            <pre key={`code-${index}`} className="lab-code" data-language={segment.language}>
              <code>{segment.content}</code>
            </pre>
          );
        }
        return segment.content
          .split(/\n{2,}/)
          .map((paragraph) => paragraph.trim())
          .filter((paragraph) => paragraph.length > 0)
          .map((paragraph, paragraphIndex) => (
            <p key={`text-${index}-${paragraphIndex}`} className="lab-text">
              {paragraph}
            </p>
          ));
      })}
    </>
  );
}
