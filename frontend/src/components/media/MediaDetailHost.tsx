'use client';

import { useEffect, useState } from 'react';
import type { ComponentProps } from 'react';

import { closeMediaDetail, useMediaDetailStore } from '@/services/media/detailController';

type MediaDetailModalComponent =
  (typeof import('@/components/media/MediaDetailModal'))['MediaDetailModal'];
type MediaDetailModalProps = ComponentProps<MediaDetailModalComponent>;

// F3: the media detail modal (with its dialogs/assist graph) must not sit in the
// first-screen JS that every page pays for. It is only needed after the user
// opens a work, so load its chunk lazily while warming it on idle. The loader is
// shared with the warm-up so a failed warm-up never pretends the chunk is ready.
let loadedModal: MediaDetailModalComponent | null = null;
let loadPromise: Promise<MediaDetailModalComponent> | null = null;

function loadModal(): Promise<MediaDetailModalComponent> {
  if (loadedModal) return Promise.resolve(loadedModal);
  if (!loadPromise) {
    loadPromise = import('@/components/media/MediaDetailModal')
      .then((module) => {
        loadedModal = module.MediaDetailModal;
        return loadedModal;
      })
      .catch((error: unknown) => {
        // Allow a later open (or the retry action) to attempt the chunk again.
        loadPromise = null;
        throw error;
      });
  }
  return loadPromise;
}

type LoadPhase = 'idle' | 'loading' | 'error';

/**
 * Single mount point for the global media detail. Any surface opens it through
 * `openMediaDetail(mediaId)`; nothing else renders its own detail modal.
 */
export function MediaDetailHost() {
  const mediaId = useMediaDetailStore((state) => state.mediaId);
  const preview = useMediaDetailStore((state) => state.preview);
  const [Modal, setModal] = useState<MediaDetailModalComponent | null>(null);
  const [phase, setPhase] = useState<LoadPhase>('idle');
  const [attempt, setAttempt] = useState(0);
  const hasTarget = mediaId !== null || preview !== null;

  // Load on the first open (and on retry), but never block chat input while the
  // chunk is in flight: a small placeholder keeps close/reload affordances.
  useEffect(() => {
    if (!hasTarget || Modal) return;
    let cancelled = false;
    loadModal()
      .then((component) => {
        if (cancelled) return;
        setModal(() => component);
        setPhase('idle');
      })
      .catch(() => {
        if (!cancelled) setPhase('error');
      });
    return () => {
      cancelled = true;
    };
  }, [hasTarget, Modal, attempt]);

  // Warm the lazy chunk while the browser is idle: first open keeps its
  // current latency, while first paint does not parse the modal graph. A
  // rejected warm-up stays silent; opening retries with the visible fallback.
  useEffect(() => {
    const warm = () => {
      void loadModal().catch(() => {
        /* opening shows the retryable fallback instead */
      });
    };
    if (typeof window.requestIdleCallback === 'function') {
      const handle = window.requestIdleCallback(warm, { timeout: 2500 });
      return () => window.cancelIdleCallback(handle);
    }
    const handle = window.setTimeout(warm, 1200);
    return () => window.clearTimeout(handle);
  }, []);

  const close = () => {
    setPhase('idle');
    closeMediaDetail();
  };

  if (Modal) {
    const modalProps: MediaDetailModalProps = {
      mediaId,
      preview,
      onClose: closeMediaDetail,
    };
    return <Modal {...modalProps} />;
  }
  if (!hasTarget) return null;

  return (
    <div
      className="media-detail-loading"
      role="dialog"
      aria-modal="true"
      aria-label="媒体详情加载中"
      data-testid="media-detail-loading"
      data-state={phase}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1100,
        display: 'grid',
        placeItems: 'center',
        background: 'rgba(0, 0, 0, 0.45)',
      }}
    >
      <div
        style={{
          background: 'var(--color-bg-container, #1f1f1f)',
          color: 'var(--color-text, #ffffff)',
          borderRadius: 12,
          padding: '20px 24px',
          minWidth: 280,
          textAlign: 'center',
        }}
      >
        <p style={{ margin: 0 }} data-testid="media-detail-loading-text">
          {phase === 'error' ? '媒体详情加载失败' : '正在加载媒体详情…'}
        </p>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'center', marginTop: 14 }}>
          {phase === 'error' && (
            <button
              type="button"
              onClick={() => {
                setPhase('loading');
                setAttempt((value) => value + 1);
              }}
            >
              重试
            </button>
          )}
          <button type="button" onClick={close}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
