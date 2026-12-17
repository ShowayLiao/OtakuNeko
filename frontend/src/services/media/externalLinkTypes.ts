/**
 * External link contracts — the *types* every media surface codes against.
 *
 * An external link is a display/navigation capability only. It is not a source
 * provider: it never performs metadata retrieval, never syncs a collection, and
 * never grants an agent any network or tool permission.
 */

import type { MediaType } from "@/services/v2/types";

export type ExternalLinkMode = "direct" | "search";

export interface ExternalLinkDefinition {
  /** Stable id; built-in platform ids are namespaced (`builtin:bilibili`). */
  id: string;
  name: string;
  /** Short label used when no platform icon is available. */
  shortLabel?: string;
  mediaTypes: MediaType[];
  enabled: boolean;
  /** Pinned links occupy the poster hover layer (at most three are shown). */
  pinned: boolean;
  order: number;
  /** `https` template with whitelisted `{variables}`. */
  urlTemplate: string;
  mode: ExternalLinkMode;
  /**
   * Optional fallback used when `mode` is `direct` but the work is missing a
   * variable the direct template requires (e.g. Bangumi without `bangumi_id`).
   * The fallback always renders as a site search, never as a fake direct hit.
   */
  searchUrlTemplate?: string;
}

/** Everything the resolver may use from a displayed work. */
export interface ExternalLinkContext {
  mediaId: string;
  mediaType: MediaType;
  title: string;
  titleOriginal?: string | null;
  titleLocalized?: string | null;
  titleEnglish?: string | null;
  year?: number | null;
  externalIds: Record<string, string>;
}

export interface ResolvedExternalLink {
  id: string;
  name: string;
  shortLabel?: string;
  href: string;
  mode: ExternalLinkMode;
}

/** Template variables a user may reference, mapped to context values. */
export const EXTERNAL_LINK_VARIABLES = [
  "title",
  "title_original",
  "title_cn",
  "title_en",
  "year",
  "bangumi_id",
  "tmdb_id",
  "imdb_id",
  "steam_id",
  /**
   * Official-site URL supplied by the catalog. It may only be used as the
   * *entire* template (`{website}`) and is validated as a credential-free
   * absolute `https` URL at resolution time; it can never be combined with
   * other template text, so it cannot be used to smuggle another host into a
   * template-backed link.
   */
  "website",
] as const;

export type ExternalLinkVariable = (typeof EXTERNAL_LINK_VARIABLES)[number];
