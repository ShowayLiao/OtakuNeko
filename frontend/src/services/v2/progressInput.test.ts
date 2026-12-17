import { describe, expect, it } from 'vitest';
import { buildProgressRecord } from './progressInput';

describe('buildProgressRecord', () => {
  it('keeps episodic units distinct and carries the current revision', () => {
    expect(
      buildProgressRecord(
        { kind: 'episodic', unit_kind: 'volume', watched_count: '3', total_units: '8' },
        2,
      ),
    ).toEqual({
      kind: 'episodic',
      unit_kind: 'volume',
      payload: { watched_count: 3, total_units: 8 },
      expected_revision: 2,
    });
  });

  it('keeps reading units and values in their own payload shape', () => {
    expect(
      buildProgressRecord(
        { kind: 'reading', unit: 'percent', position: '42.5', total: '100' },
        0,
      ),
    ).toEqual({
      kind: 'reading',
      unit_kind: '',
      payload: { unit: 'percent', position: 42.5, total: 100 },
      expected_revision: 0,
    });
  });

  it('rejects counts beyond the declared total', () => {
    expect(() =>
      buildProgressRecord(
        { kind: 'episodic', unit_kind: 'episode', watched_count: '12', total_units: '10' },
        0,
      ),
    ).toThrow('已完成数量不能大于总数量');
  });
});
