import type { EpisodicUnitKind, ReadingUnit } from './types';
import type { SetProgressRecord } from './progress';

export type ProgressDraft =
  | {
      kind: 'episodic';
      unit_kind: EpisodicUnitKind;
      watched_count: string;
      total_units: string;
    }
  | { kind: 'completion'; completed: boolean }
  | { kind: 'reading'; unit: ReadingUnit; position: string; total: string };

function nonNegativeInteger(value: string, label: string): number {
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed < 0) {
    throw new Error(`${label} 必须是大于或等于 0 的整数。`);
  }
  return parsed;
}

function optionalTotal(value: string, label: string): number | null {
  return value.trim() ? nonNegativeInteger(value, label) : null;
}

export function buildProgressRecord(
  draft: ProgressDraft,
  expectedRevision: number,
): SetProgressRecord {
  if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) {
    throw new Error('进度版本无效，请重新读取后再试。');
  }

  if (draft.kind === 'episodic') {
    const watchedCount = nonNegativeInteger(draft.watched_count, '已完成数量');
    const totalUnits = optionalTotal(draft.total_units, '总数量');
    if (totalUnits !== null && watchedCount > totalUnits) {
      throw new Error('已完成数量不能大于总数量。');
    }
    return {
      kind: 'episodic',
      unit_kind: draft.unit_kind,
      payload: { watched_count: watchedCount, total_units: totalUnits },
      expected_revision: expectedRevision,
    };
  }

  if (draft.kind === 'completion') {
    return {
      kind: 'completion',
      unit_kind: '',
      payload: { completed: draft.completed },
      expected_revision: expectedRevision,
    };
  }

  const position = Number(draft.position);
  if (!Number.isFinite(position) || position < 0) {
    throw new Error('进度位置必须是大于或等于 0 的数字。');
  }
  const total = optionalTotal(draft.total, '总量');
  if (total !== null && position > total) {
    throw new Error('进度位置不能大于总量。');
  }
  return {
    kind: 'reading',
    unit_kind: '',
    payload: { unit: draft.unit, position, total },
    expected_revision: expectedRevision,
  };
}
