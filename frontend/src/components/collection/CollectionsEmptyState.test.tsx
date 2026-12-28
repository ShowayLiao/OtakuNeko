import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('antd', () => ({
  Button: ({
    children,
    icon,
    onClick,
    type,
  }: {
    children?: ReactNode;
    icon?: ReactNode;
    onClick?: () => void;
    type?: string;
  }) => (
    <button type="button" data-variant={type ?? 'default'} onClick={onClick}>
      {icon}
      {children}
    </button>
  ),
}));

import { CollectionsEmptyState } from './CollectionsEmptyState';

function mockMatchMedia(matches: boolean) {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: query.includes('prefers-reduced-motion') ? matches : false,
      media: query,
      onchange: null,
      addEventListener: (_: string, listener: (event: MediaQueryListEvent) => void) => {
        listeners.add(listener);
      },
      removeEventListener: (_: string, listener: (event: MediaQueryListEvent) => void) => {
        listeners.delete(listener);
      },
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
}

describe('CollectionsEmptyState', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('renders centered mascot, copy, and dual CTAs wired to callbacks', () => {
    mockMatchMedia(false);
    const onSearchWorks = vi.fn();
    const onAddWork = vi.fn();

    render(
      <CollectionsEmptyState
        onSearchWorks={onSearchWorks}
        onAddWork={onAddWork}
      />,
    );

    expect(screen.getByTestId('collections-empty-welcome')).toBeTruthy();
    expect(screen.getByRole('heading', { name: '收藏库还是空的' })).toBeTruthy();
    expect(screen.getByTestId('collections-empty-mascot').getAttribute('data-neko-play')).toBe('loop');

    fireEvent.click(screen.getByRole('button', { name: '搜索作品' }));
    expect(onSearchWorks).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByRole('button', { name: '添加作品' }));
    expect(onAddWork).toHaveBeenCalledOnce();
  });

  it('renders static SVG when prefers-reduced-motion is enabled', () => {
    mockMatchMedia(true);

    render(
      <CollectionsEmptyState
        onSearchWorks={vi.fn()}
        onAddWork={vi.fn()}
      />,
    );

    const mascot = screen.getByTestId('collections-empty-mascot');
    expect(mascot.getAttribute('data-neko-play')).toBe('still');
    expect(mascot.querySelector('style')).toBeNull();
  });
});
