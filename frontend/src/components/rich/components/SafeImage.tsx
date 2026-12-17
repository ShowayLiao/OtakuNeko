"use client";

// GENUI-R3 rich content — safe remote image with skeleton + graceful fallback.
//
// Contract §6.1/§5.2: https allowlist, `loading="lazy"`, `referrerpolicy="no-referrer"`,
// skeleton while loading and a readable placeholder on failure (never a broken
// icon and never fabricated content). The display preference can turn remote
// images off; the placeholder keeps alt text readable in that case too.

import { useEffect, useState } from "react";

import { useGenuiPreferences } from "../preferences";
import { cx, fallbackInitial, isAllowedRichUrl } from "./mediaUtils";

export type SafeImageAspect = "poster" | "wide" | "square";

export interface SafeImageProps {
  /** Remote URL; anything outside the allowlist renders as a placeholder. */
  src?: string;
  /** Required textual description (also used for the fallback label). */
  alt: string;
  aspect?: SafeImageAspect;
  /** Circular frame (person avatars). */
  round?: boolean;
  /** Short label shown inside the placeholder; defaults to the alt initial. */
  fallbackLabel?: string;
  className?: string;
  testId?: string;
  /**
   * Reports whether the placeholder is shown (missing/blocked URL or a failed
   * load). Media cards mirror it into `data-fallback` so browser e2e can assert
   * the degraded rendering path.
   */
  onFallbackChange?: (fallback: boolean) => void;
}

/**
 * Renders one remote image inside a fixed-aspect frame.
 *
 * `failedSrc` / `loadedSrc` compare against the current `src`, so switching the
 * source (e.g. another media item in the same dialog slot) automatically resets
 * the visual state without an effect-driven state hop.
 */
export function SafeImage({
  src,
  alt,
  aspect = "poster",
  round = false,
  fallbackLabel,
  className,
  testId = "rich-image",
  onFallbackChange,
}: SafeImageProps) {
  const prefs = useGenuiPreferences();
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [loadedSrc, setLoadedSrc] = useState<string | null>(null);

  const imagesAllowed = prefs.images !== "off";
  const usable = imagesAllowed && isAllowedRichUrl(src);
  const failed = failedSrc === src;
  const loaded = loadedSrc === src;
  const fallback = !usable || failed;

  useEffect(() => {
    onFallbackChange?.(fallback);
  }, [fallback, onFallbackChange]);

  const frameClass = cx(
    "rich-image",
    `rich-image--${aspect}`,
    round && "rich-image--round",
    className,
  );

  if (fallback) {
    return (
      <div
        className={cx(frameClass, "rich-image--fallback")}
        role="img"
        aria-label={alt}
        data-testid={`${testId}-fallback`}
      >
        <span className="rich-image__fallback-label" aria-hidden="true">
          {fallbackLabel ?? fallbackInitial(alt)}
        </span>
      </div>
    );
  }

  return (
    <div className={cx(frameClass, loaded ? "rich-image--loaded" : "rich-image--loading")}>
      {!loaded && <span className="rich-image__skeleton" aria-hidden="true" />}
      {/* eslint-disable-next-line @next/next/no-img-element -- allowlisted remote thumbnail; next/image would add its own host allowlist/optimizer for no visual gain here */}
      <img
        className="rich-image__img"
        src={src}
        alt={alt}
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        onLoad={() => setLoadedSrc(src ?? null)}
        onError={() => setFailedSrc(src ?? null)}
        data-testid={testId}
      />
    </div>
  );
}
