// GENUI-R3 rich content — shared helpers for the leaf components.
//
// Leaf components receive already-validated nodes from `registry.tsx`; these
// helpers only guard rendering concerns that the protocol also checks:
// URL allowlist (contract §6.1), readable labels, and defensive formatting.
// Never synthesize media data here: missing optional fields stay missing.

import {
  RICH_CONTROL_CHARS,
  RICH_IMAGE_HOSTS,
  RICH_LIMITS,
} from "../schema.generated";
import type { MediaItem, MediaType } from "../types";

export const UNKNOWN_SOURCE_LABEL = "未知来源";

/** `source_name` is contract-required but may arrive blank from a broken tool
 * result; a readable placeholder beats an empty eyebrow/footer. */
export function sourceLabel(name: string | undefined): string {
  return name && name.trim().length > 0 ? name : UNKNOWN_SOURCE_LABEL;
}

/**
 * Contract §6.1 / schema URL policy: only https, no userinfo, no IP literal,
 * exact allowlisted host or one of its subdomains, default https port only,
 * <= 2048 chars and no control characters/whitespace. This is the single
 * implementation shared by the validator and every render-side link/image
 * guard (SafeImage, MediaDetailBody), so validation and rendering agree.
 */
export function isAllowedRichUrl(raw: string | undefined | null): raw is string {
  if (typeof raw !== "string") return false;
  const value = raw.trim();
  if (!value || value.length > RICH_LIMITS.maxUrlLength) return false;
  if (RICH_CONTROL_CHARS.test(value) || /\s/.test(value)) return false;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return false;
  }
  if (url.protocol !== "https:") return false;
  if (url.username || url.password) return false;
  // Explicit default :443 is normalized to "" and allowed; any other port is not.
  if (url.port !== "") return false;
  if (hostnameIsIpLiteral(url.hostname)) return false;
  const host = url.hostname.toLowerCase();
  if (!host) return false;
  return (RICH_IMAGE_HOSTS as readonly string[]).some(
    (allowed) => host === allowed || host.endsWith(`.${allowed}`),
  );
}

function hostnameIsIpLiteral(hostname: string): boolean {
  if (hostname.startsWith("[")) return true; // IPv6 literal
  if (hostname.includes(":")) return true;
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname)) return true;
  return /^\d+$/.test(hostname);
}

/** Human readable media-type label; unknown values handled defensively. */
export function mediaTypeLabel(mediaType: MediaType | string | undefined): string {
  switch (mediaType) {
    case "movie":
      return "电影";
    case "tv":
      return "剧集";
    case "anime":
      return "动画";
    case "book":
      return "书籍";
    case "manga":
      return "漫画";
    case "game":
      return "游戏";
    case "music":
      return "音乐";
    default:
      return "";
  }
}

/** `1999 · 电影` style meta fragments, skipping unknown/missing values. */
export function mediaMeta(item: MediaItem): string[] {
  const meta: string[] = [];
  if (typeof item.year === "number") meta.push(String(item.year));
  const kind = mediaTypeLabel(item.media_type);
  if (kind) meta.push(kind);
  if (typeof item.episodes === "number" && item.episodes > 0) meta.push(`${item.episodes} 集`);
  if (item.status) meta.push(item.status);
  return meta;
}

/** Rating value is 0–10 with scale fixed to 10; show one decimal. */
export function ratingText(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

/** First characters for a missing-image fallback (never fabricated titles). */
export function fallbackInitial(title: string | undefined): string {
  const text = (title ?? "").trim();
  return text ? Array.from(text)[0].toUpperCase() : "?";
}

/** Multi-line body text stays a single text node; CSS clamps the overflow. */
export function joinNames(values: readonly string[] | undefined): string {
  return values && values.length > 0 ? values.join(" / ") : "";
}

export function cx(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(" ");
}
