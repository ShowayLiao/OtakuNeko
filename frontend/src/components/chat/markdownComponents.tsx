"use client";

import type { ReactNode } from "react";

import { safeExternalHost, toSafeExternalHref } from "@/lib/safeExternalLink";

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
