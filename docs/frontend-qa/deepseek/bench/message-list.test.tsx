import { it, expect, vi } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import React from 'react';
import MessageList from '@/components/chat/MessageList';
import type { Message } from '@/stores/useChatStore';

vi.mock('@/services/media/detailController', () => ({ openMediaDetail: vi.fn() }));

// "isolated" and "batch4" are cost probes. Neither is a production implementation.
it('profiles 24 deltas and checks the final article text', () => {
  const orig = console.error;
  let repeated = 0;
  const spy = vi.spyOn(console, 'error').mockImplementation((...args) => {
    if (String(args[0]).includes('[antd: Image]') && String(args[0]).includes('rootClassName') && repeated++ > 0) return;
    orig(...args);
  });
  try {
    for (const n of [10, 100, 200]) {
      const past = Array.from({ length: n }, (_, i): Message => ({
        id: 'm' + i, role: i % 2 ? 'assistant' : 'user', createdAt: null,
        content: i % 2 ? '**Answer** ' + i + '\n\nHere are the results.' : 'Question ' + i,
      }));
      const seg = Array.from({ length: 24 }, (_, i) => ' part' + i);
      const history = <MessageList messages={past} loading={false} />;
      const costs = { full: [] as number[], isolated: [] as number[], batch4: [] as number[] };
      type Mode = keyof typeof costs;
      const tree = (mode: Mode, k: number) => {
        const live: Message = { id: 'live', role: 'assistant', createdAt: null,
          content: 'Hello' + seg.slice(0, k).join('') };
        return mode === 'isolated'
          ? <>{history}<MessageList messages={[live]} loading /></>
          : <MessageList messages={[...past, live]} loading />;
      };
      let ref: string[] | undefined;
      for (let round = 0; round < 6; round++) {
        const order: Mode[] = round % 2 ? ['isolated', 'batch4', 'full'] : ['full', 'batch4', 'isolated'];
        for (const mode of order) {
          const v = render(tree(mode, 0));
          const step = mode === 'batch4' ? 4 : 1;
          const start = performance.now();
          for (let i = step; i <= seg.length; i += step) v.rerender(tree(mode, i));
          if (round) costs[mode].push(performance.now() - start);
          // Markdown nests another article inside the message container.
          const output = Array.from(v.container.querySelectorAll('article[data-message-id]'), a => a.textContent ?? '');
          ref ??= output;
          expect(output).toHaveLength(n + 1);
          expect(output).toEqual(ref);
          expect(output.at(-1)).toContain('Hello' + seg.join(''));
          cleanup();
        }
      }
      for (const [mode, values] of Object.entries(costs)) {
        const ms = values.sort((a, b) => a - b).map(x => +x.toFixed(1));
        console.log('UI-bench', JSON.stringify({ history: n, mode, medianMs: ms[2], samplesMs: ms }));
      }
    }
  } finally {
    cleanup();
    spy.mockRestore();
  }
}, 180000);
