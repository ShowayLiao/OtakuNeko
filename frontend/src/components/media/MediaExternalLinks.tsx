'use client';

import { ExternalLink } from 'lucide-react';
import { useMemo, type MouseEvent } from 'react';

import { externalLinkContextOf } from '@/components/media/externalLinkContext';
import type { MediaDisplayModel } from '@/services/media/displayModel';
import { useExternalLinks } from '@/services/media/externalLinks';

export interface MediaExternalLinksProps {
  media: MediaDisplayModel;
  /** Upper bound on rendered links; omitted = every resolved link. */
  limit?: number;
  /** Space-saving variant: short labels only (poster/detail toolbars). */
  compact?: boolean;
}

function linkTooltip(name: string, mode: 'direct' | 'search'): string {
  return mode === 'direct' ? `在 ${name} 打开作品页面` : `在 ${name} 搜索作品`;
}

/**
 * External-platform links for one work. Display/navigation only: every link
 * opens a new tab with `noopener noreferrer` and never bubbles into the poster
 * or detail-card click handler.
 */
export function MediaExternalLinks({ media, limit, compact = false }: MediaExternalLinksProps) {
  const { resolved } = useExternalLinks();
  const links = useMemo(() => {
    const all = resolved(externalLinkContextOf(media));
    return typeof limit === 'number' && limit >= 0 ? all.slice(0, limit) : all;
  }, [media, resolved, limit]);

  if (links.length === 0) return null;

  const stop = (event: MouseEvent) => event.stopPropagation();

  return (
    <div
      className="media-external-links flex flex-wrap items-center gap-1.5"
      data-testid="media-external-links"
      role="group"
      aria-label="外部链接"
      onClick={stop}
      onKeyDown={(event) => event.stopPropagation()}
    >
      {links.map((link) => {
        const tooltip = linkTooltip(link.name, link.mode);
        const label = link.shortLabel ?? link.name;
        return (
          <a
            key={link.id}
            className={
              compact
                ? 'media-external-links__link inline-flex h-6 min-w-6 items-center justify-center rounded-md px-1.5 text-[11px] font-semibold transition-colors'
                : 'media-external-links__link inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[12px] transition-colors'
            }
            data-testid={`media-external-link-${link.id}`}
            href={link.href}
            target="_blank"
            rel="noopener noreferrer"
            title={tooltip}
            aria-label={tooltip}
            onClick={stop}
          >
            {compact ? (
              <span aria-hidden="true">{label}</span>
            ) : (
              <>
                <ExternalLink size={13} aria-hidden="true" />
                <span>{link.name}</span>
              </>
            )}
          </a>
        );
      })}
    </div>
  );
}
