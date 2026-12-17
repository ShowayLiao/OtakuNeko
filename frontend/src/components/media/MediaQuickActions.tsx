'use client';

import { ExternalLink } from 'lucide-react';
import { useMemo } from 'react';

import BilibiliIcon from '@/components/collection/BilibiliIcon';
import { externalLinkContextOf } from '@/components/media/externalLinkContext';
import { MediaActionMenu } from '@/components/media/MediaActionMenu';
import type { MediaDisplayModel } from '@/services/media/displayModel';
import { useExternalLinks } from '@/services/media/externalLinks';

const MAX_QUICK_LINKS = 3;

function PlatformGlyph({ id, label }: { id: string; label: string }) {
  if (id.includes('bilibili')) return <BilibiliIcon aria-hidden style={{ fontSize: 17 }} />;
  if (label && label.length <= 4) {
    return (
      <span className="media-quick-actions__label" aria-hidden>
        {label}
      </span>
    );
  }
  return <ExternalLink aria-hidden size={16} />;
}

/**
 * Top-right translucent capsule (P4): up to three configured external platforms
 * plus the shared "more" menu. It is an overlay scoped to the cover, so showing
 * it never changes the card box, and it only appears on hover/focus on desktop.
 */
export function MediaQuickActions({ media }: { media: MediaDisplayModel }) {
  const { resolved } = useExternalLinks();

  const links = useMemo(
    () => resolved(externalLinkContextOf(media)).slice(0, MAX_QUICK_LINKS),
    [media, resolved],
  );

  return (
    <div
      className="media-quick-actions"
      onClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
    >
      {links.map((link) => {
        const action = link.mode === 'direct' ? '打开作品页面' : '搜索作品';
        const label = `在 ${link.name} ${action}`;
        return (
          <a
            key={link.id}
            className="media-quick-actions__link"
            href={link.href}
            target="_blank"
            rel="noopener noreferrer"
            title={label}
            aria-label={label}
          >
            <PlatformGlyph id={link.id} label={link.shortLabel ?? ''} />
          </a>
        );
      })}
      <MediaActionMenu media={media} variant="overlay" />
    </div>
  );
}
