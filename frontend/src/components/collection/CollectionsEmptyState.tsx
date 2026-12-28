'use client';

import { Button } from 'antd';
import { Plus, Search } from 'lucide-react';

import { NekoMascot } from '@/components/brand';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';

import styles from './CollectionsEmptyState.module.css';

interface CollectionsEmptyStateProps {
  onSearchWorks: () => void;
  onAddWork: () => void;
}

function FourPointStar({ className }: { className: string }) {
  return (
    <svg
      viewBox="-36 -36 72 72"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      <path
        fill="currentColor"
        d="M-3 -26Q0 -34 3 -26C7 -12 12 -7 25 -3Q33 0 25 3C12 7 7 12 3 26Q0 34 -3 26C-7 12 -12 7 -25 3Q-33 0 -25 -3C-12 -7 -7 -12 -3 -26Z"
      />
    </svg>
  );
}

/**
 * Welcome empty state shown only when the user's collection library has no
 * items at all and no search/filter is active.
 */
export function CollectionsEmptyState({
  onSearchWorks,
  onAddWork,
}: CollectionsEmptyStateProps) {
  const reducedMotion = usePrefersReducedMotion();

  return (
    <section
      className={styles.container}
      data-testid="collections-empty-welcome"
      aria-label="收藏库为空"
    >
      <div className={styles.backdrop} aria-hidden="true">
        <div className={styles.backdropGlow} />
        <div className={styles.backdropGrid} />
      </div>

      <div className={styles.mascotCluster}>
        <div className={styles.mascotHalo} aria-hidden="true" />
        <FourPointStar className={`${styles.sparkle} ${styles.sparklePrimary}`} />
        <FourPointStar className={`${styles.sparkle} ${styles.sparkleSecondary}`} />
        <FourPointStar className={`${styles.sparkle} ${styles.sparkleAccent}`} />
        <span className={styles.mascotFrame}>
          <span className={styles.mascotTile}>
            <NekoMascot
              action="watch"
              play={reducedMotion ? 'still' : 'loop'}
              size={84}
              decorative
              testId="collections-empty-mascot"
            />
          </span>
        </span>
      </div>

      <h2 className={styles.title}>收藏库还是空的</h2>
      <p className={styles.description}>
        从搜索或添加第一部作品开始，慢慢整理你的动画、剧集、电影、书籍与游戏清单。
      </p>

      <div className={styles.actions}>
        <Button icon={<Search size={15} aria-hidden="true" />} onClick={onSearchWorks}>
          搜索作品
        </Button>
        <Button
          type="primary"
          icon={<Plus size={15} aria-hidden="true" />}
          onClick={onAddWork}
        >
          添加作品
        </Button>
      </div>
    </section>
  );
}
