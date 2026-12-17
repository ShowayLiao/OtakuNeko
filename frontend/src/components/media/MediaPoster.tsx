'use client';

import { BookOpen, Film, Gamepad2, ImageOff, Library, Music, RotateCw } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import type { MediaType } from '@/services/v2/types';

export interface MediaPosterProps {
  src: string | null | undefined;
  alt: string;
  className?: string;
  /** Drives the neutral "no cover" glyph; purely presentational. */
  mediaType?: MediaType;
  /** Extra content layered inside the poster box (quick actions, badges). */
  children?: ReactNode;
}

// TMDB serves posters from image.tmdb.org, which CNAMEs to the Bunny CDN host
// below. On networks where the official hostname is unreachable (observed:
// TLS handshake reset) the CDN hostname still serves the same object, so a
// failed TMDB cover is retried once against it before showing an error state.
const TMDB_IMAGE_HOST = 'https://image.tmdb.org/';
const TMDB_IMAGE_CDN_HOST = 'https://tmdb-image-prod.b-cdn.net/';

function tmdbCdnFallback(url: string): string | null {
  if (!url.startsWith(TMDB_IMAGE_HOST)) {
    return null;
  }
  return `${TMDB_IMAGE_CDN_HOST}${url.slice(TMDB_IMAGE_HOST.length)}`;
}

const TYPE_ICONS = {
  anime: Film,
  tv: Film,
  movie: Film,
  book: BookOpen,
  manga: BookOpen,
  game: Gamepad2,
  music: Music,
  other: Library,
} as const;

/**
 * Renders a single catalog cover at the canonical 2:3 ratio.
 *
 * Three states are kept distinct on purpose: loading (fixed-ratio skeleton, so
 * the grid never shifts), no stored cover (neutral type glyph — this is data,
 * not an error), and a failed request (retryable, never turned into "no cover").
 */
export function MediaPoster({ src, alt, className, mediaType = 'other', children }: MediaPosterProps) {
  // Track per-URL outcomes instead of resetting in an effect, so a new cover URL
  // in the same slot renders immediately while the previous state is forgotten.
  const [loadedSrc, setLoadedSrc] = useState<string | null>(null);
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [cdnFallbackSrc, setCdnFallbackSrc] = useState<string | null>(null);
  const [retryToken, setRetryToken] = useState(0);

  const url = src ?? null;
  const hasSource = url !== null && url !== '';
  const fallbackUrl = hasSource ? tmdbCdnFallback(url) : null;
  const usingFallback = hasSource && fallbackUrl !== null && cdnFallbackSrc === url;
  const requestUrl = usingFallback ? (fallbackUrl ?? url) : url;
  const failed = hasSource && failedSrc === url && (fallbackUrl === null || usingFallback);
  const loaded = hasSource && loadedSrc === url;
  const loading = hasSource && !failed && !loaded;
  const TypeIcon = TYPE_ICONS[mediaType] ?? TYPE_ICONS.other;

  return (
    <div className={className ? `media-poster ${className}` : 'media-poster'}>
      {hasSource && !failed ? (
        // eslint-disable-next-line @next/next/no-img-element -- catalog covers can come from arbitrary provider hosts
        <img
          key={`${requestUrl}#${retryToken}`}
          src={requestUrl ?? undefined}
          alt={alt}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          data-loaded={loaded ? 'true' : 'false'}
          onLoad={() => setLoadedSrc(url)}
          onError={() => {
            if (hasSource && url !== null && !usingFallback && fallbackUrl !== null) {
              setCdnFallbackSrc(url);
              return;
            }
            setFailedSrc(url);
          }}
        />
      ) : null}

      {loading ? <div className="media-poster__skeleton" aria-hidden /> : null}

      {!hasSource ? (
        <div className="media-poster__placeholder" role="img" aria-label={`${alt}：暂无封面`}>
          <TypeIcon aria-hidden size={26} strokeWidth={1.6} />
          <span>暂无封面</span>
        </div>
      ) : null}

      {failed ? (
        <div className="media-poster__placeholder" role="img" aria-label={`${alt}：封面加载失败`}>
          <ImageOff aria-hidden size={24} strokeWidth={1.6} />
          <span>封面加载失败</span>
          <button
            type="button"
            className="media-poster__retry"
            onClick={() => {
              setFailedSrc(null);
              setLoadedSrc(null);
              setCdnFallbackSrc(null);
              setRetryToken((token) => token + 1);
            }}
          >
            <RotateCw aria-hidden size={12} />
            重试
          </button>
        </div>
      ) : null}

      {children}
    </div>
  );
}
