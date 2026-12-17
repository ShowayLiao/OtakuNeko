/**
 * 每周计划页的拖拽标识与数据类型。
 * 集中在这里，避免各组件重复拼接字符串、猜测数据形状。
 */

export type DraggedItem =
  | { kind: 'media'; mediaId: string }
  | { kind: 'plan'; planId: string };

export function mediaDraggableId(source: 'library' | 'pin', mediaId: string): string {
  return `${source}:${mediaId}`;
}

export function planDraggableId(planId: string): string {
  return `plan:${planId}`;
}
