"use client";

import {
  Children,
  cloneElement,
  isValidElement,
  type CSSProperties,
  type ReactElement,
  type ReactNode,
} from "react";

import { safeExternalHost, toSafeExternalHref } from "@/lib/safeExternalLink";

const NUMERIC_CELL_RE =
  /^[+-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|分|人|集|话|卷|章|部|次|天))?$|^[+-]?\d+(?:\.\d+)?(?:\s*(?:%|分|人|集|话|卷|章|部|次|天))?$/;

function extractCellText(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractCellText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractCellText(node.props.children);
  }
  return "";
}

function isNumericCellText(text: string): boolean {
  const trimmed = text.trim();
  return trimmed.length > 0 && NUMERIC_CELL_RE.test(trimmed);
}

type TableElementProps = {
  children?: ReactNode;
  style?: CSSProperties;
  "data-numeric"?: string;
};

function rowCells(row: ReactElement<TableElementProps>): ReactElement<TableElementProps>[] {
  return Children.toArray(row.props.children).filter(isValidElement<TableElementProps>);
}

function detectNumericColumns(children: ReactNode): boolean[] {
  const columnSawValue: boolean[] = [];
  const columnAllNumeric: boolean[] = [];

  for (const section of Children.toArray(children)) {
    if (!isValidElement<TableElementProps>(section) || section.type !== "tbody") {
      continue;
    }
    for (const row of Children.toArray(section.props.children)) {
      if (!isValidElement<TableElementProps>(row) || row.type !== "tr") {
        continue;
      }
      const cells = rowCells(row);
      cells.forEach((cell, index) => {
        const text = extractCellText(cell.props.children).trim();
        if (!text) return;
        columnSawValue[index] = true;
        if (columnAllNumeric[index] === undefined) {
          columnAllNumeric[index] = isNumericCellText(text);
        } else if (columnAllNumeric[index] && !isNumericCellText(text)) {
          columnAllNumeric[index] = false;
        }
      });
    }
  }

  return columnSawValue.map((seen, index) => seen && columnAllNumeric[index] === true);
}

function markNumericSection(
  section: ReactElement<TableElementProps>,
  numericColumns: boolean[],
): ReactElement<TableElementProps> {
  const nextRows = Children.map(section.props.children, (row) => {
    if (!isValidElement<TableElementProps>(row) || row.type !== "tr") {
      return row;
    }
    let colIndex = 0;
    const nextCells = Children.map(row.props.children, (cell) => {
      if (
        !isValidElement<TableElementProps>(cell) ||
        (cell.type !== "th" && cell.type !== "td")
      ) {
        return cell;
      }
      const current = colIndex++;
      if (!numericColumns[current] || cell.props.style?.textAlign) {
        return cell;
      }
      return cloneElement(cell, { "data-numeric": "true" });
    });
    return cloneElement(row, undefined, nextCells);
  });
  return cloneElement(section, undefined, nextRows);
}

/**
 * Markdown `table` override: wraps tables in a dedicated scroll container so
 * headers, row rules and borders always span 100% of the card frame (even
 * against @lobehub/ui's default `display: block` table rule), and right-aligns
 * purely numeric columns for easy vertical scanning.
 */
function ChatMarkdownTable({ children }: { children?: ReactNode }) {
  const numericColumns = detectNumericColumns(children);
  const hasNumericColumn = numericColumns.some(Boolean);
  const enhancedChildren = hasNumericColumn
    ? Children.map(children, (section) => {
        if (
          !isValidElement<TableElementProps>(section) ||
          (section.type !== "thead" && section.type !== "tbody")
        ) {
          return section;
        }
        return markNumericSection(section, numericColumns);
      })
    : children;

  return (
    <div
      className="chat-table-scroll"
      tabIndex={0}
      role="region"
      aria-label="数据表格"
    >
      <table className="chat-markdown-table">{enhancedChildren}</table>
    </div>
  );
}

/**
 * Markdown `a` override: safe URLs open in a new tab without a window opener,
 * anything unsafe degrades to plain text. Links in model output are untrusted
 * display data, so they must never become javascript:/data:/file: navigation.
 * react-markdown also injects an AST `node` prop; it is ignored, never spread.
 */
export function SafeExternalLink({
  href,
  title,
  children,
}: {
  href?: string;
  title?: string;
  children?: ReactNode;
}) {
  const safeHref = toSafeExternalHref(href);
  if (!safeHref) {
    return <span title={title}>{children}</span>;
  }
  return (
    <a href={safeHref} title={title} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

/**
 * Third-party media must never be fetched automatically: a remote `src` would
 * leak the reader's IP/referrer to an untrusted host before any interaction.
 * These overrides keep the textual identity and, at most, a click-time href.
 */
function BlockedRemoteMedia({
  kind,
  src,
  label,
}: {
  kind: string;
  src?: unknown;
  label?: string | null;
}) {
  const safeSrc = typeof src === "string" ? src : undefined;
  const safeHref = toSafeExternalHref(safeSrc);
  const host = safeExternalHost(safeSrc);
  return (
    <span
      className="inline-flex max-w-full flex-wrap items-baseline gap-1.5 rounded-md border border-[var(--chat-border)] bg-[var(--chat-fill)] px-2 py-1 text-xs text-[var(--chat-text-secondary)]"
      data-testid="remote-media-blocked"
      data-media-kind={kind}
    >
      <span>外部{kind}未自动加载</span>
      {label && <span className="truncate">{label}</span>}
      {host && <span className="opacity-70">{host}</span>}
      {safeHref && (
        <a
          href={safeHref}
          target="_blank"
          rel="noopener noreferrer"
          className="underline underline-offset-2"
        >
          在浏览器中打开
        </a>
      )}
    </span>
  );
}

type MediaProps = { src?: unknown; alt?: string; title?: string };

export const markdownComponents = {
  a: SafeExternalLink,
  table: ChatMarkdownTable,
  img: ({ src, alt, title }: MediaProps) => (
    <BlockedRemoteMedia kind="图片" src={src} label={alt || title} />
  ),
  video: ({ src, title }: MediaProps) => (
    <BlockedRemoteMedia kind="视频" src={src} label={title} />
  ),
  audio: ({ src, title }: MediaProps) => (
    <BlockedRemoteMedia kind="音频" src={src} label={title} />
  ),
  iframe: ({ src, title }: MediaProps) => (
    <BlockedRemoteMedia kind="嵌入页面" src={src} label={title} />
  ),
  embed: ({ src, title }: MediaProps) => (
    <BlockedRemoteMedia kind="嵌入内容" src={src} label={title} />
  ),
  object: ({ title }: MediaProps) => (
    <BlockedRemoteMedia kind="嵌入对象" label={title} />
  ),
};
