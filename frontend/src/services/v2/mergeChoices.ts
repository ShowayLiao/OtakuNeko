import type { MergeChoiceValue, MergePreviewField } from './types';

const LIBRARY_ITEM_FIELD = '__library_item__';
const LIBRARY_BACKED_FIELDS = new Set([
  'status',
  'rating',
  'notes',
  'episode_progress',
  'volume_progress',
]);

export function selectionKey(field: Pick<MergePreviewField, 'snapshot_item_id' | 'field'>): string {
  return `${field.snapshot_item_id}\u0000${field.field}`;
}

export function defaultMergeChoice(allowed: MergeChoiceValue[]): MergeChoiceValue | undefined {
  if (allowed.includes('keep_local')) return 'keep_local';
  if (allowed.includes('skip')) return 'skip';
  return allowed[0];
}

function safeChoiceWithoutRemote(field: MergePreviewField): MergeChoiceValue | undefined {
  if (field.permitted_choices.includes('keep_local')) return 'keep_local';
  if (field.permitted_choices.includes('skip')) return 'skip';
  return field.permitted_choices.find((choice) => choice !== 'use_remote');
}

/** Keep field choices consistent with the backend's Library-item dependency. */
export function updateMergeChoice(
  fields: MergePreviewField[],
  current: Record<string, MergeChoiceValue>,
  changed: MergePreviewField,
  value: MergeChoiceValue,
): Record<string, MergeChoiceValue> {
  const next = { ...current, [selectionKey(changed)]: value };
  const related = fields.filter((field) => field.snapshot_item_id === changed.snapshot_item_id);
  const libraryItem = related.find((field) => field.field === LIBRARY_ITEM_FIELD);

  if (
    LIBRARY_BACKED_FIELDS.has(changed.field) &&
    value === 'use_remote' &&
    libraryItem?.permitted_choices.includes('use_remote')
  ) {
    next[selectionKey(libraryItem)] = 'use_remote';
  }

  if (changed.field === LIBRARY_ITEM_FIELD && value !== 'use_remote') {
    const adoptedFields = related.filter(
      (field) => LIBRARY_BACKED_FIELDS.has(field.field) && next[selectionKey(field)] === 'use_remote',
    );
    const canStopCreation = adoptedFields.every((field) => safeChoiceWithoutRemote(field) !== undefined);
    if (!canStopCreation) {
      next[selectionKey(changed)] = 'use_remote';
    } else {
      for (const field of adoptedFields) {
        next[selectionKey(field)] = safeChoiceWithoutRemote(field) ?? next[selectionKey(field)];
      }
    }
  }

  return next;
}
