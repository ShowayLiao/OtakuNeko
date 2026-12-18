/**
 * 交互卡片的选择状态（草稿态）+ 提交引用构造。
 *
 * - 只活在页面内存：不写 localStorage、不进 Session、不随回答一起回传；
 * - 以「消息 + 块序号」为作用域，流式重渲染与放大弹窗共享同一份选择；
 * - 「加入输入框」构造 ui_selection 引用，交给既有 composer 引用机制；
 * - 发送成功后才清空该卡选择，发送失败保留，便于重试。
 */

import { useSyncExternalStore } from "react";
import type { AgentReferenceItem } from "@/services/agent/client";
import type { ComposerReference } from "../chat/references";
import { newReferenceId } from "../chat/references";
import type {
  GenuiControlNode,
  GenuiSelectionMap,
  ValidatedGenuiBlock,
} from "./schema";

type BlockSelections = Record<string, string[]>;

const selections = new Map<string, BlockSelections>();
const snapshots = new Map<string, GenuiSelectionMap>();
const listeners = new Set<() => void>();

/**
 * 归一消息键：流式草稿消息 id 形如 `assistant-<runId>`，提交后的 transcript
 * 条目 id 形如 `<runId>:assistant`，两者指同一条回答。归一到 run 作用域后，
 * 流式结束/提交瞬间不会丢掉用户已做的选择。
 */
export function normalizeGenuiMessageKey(messageKey: string): string {
  const assistantPrefix = "assistant-";
  const assistantSuffix = ":assistant";
  if (messageKey.startsWith(assistantPrefix)) {
    return messageKey.slice(assistantPrefix.length);
  }
  if (messageKey.endsWith(assistantSuffix)) {
    return messageKey.slice(0, -assistantSuffix.length);
  }
  return messageKey;
}

/** 块作用域键：同一消息的同一块序号在所有实例间共享选择。 */
export function genuiBlockKey(messageKey: string, blockIndex: number): string {
  return `${normalizeGenuiMessageKey(messageKey)}:${blockIndex}`;
}

function emptySelections(): GenuiSelectionMap {
  return Object.freeze({});
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function notify(): void {
  for (const listener of Array.from(listeners)) listener();
}

function snapshotOf(key: string): GenuiSelectionMap {
  const cached = snapshots.get(key);
  if (cached) return cached;
  const current = selections.get(key);
  const value = current ? Object.freeze({ ...current }) : emptySelections();
  snapshots.set(key, value);
  return value;
}

export function getGenuiSelections(key: string): GenuiSelectionMap {
  return snapshotOf(key);
}

function normalizeValues(values: readonly string[]): string[] {
  return Array.from(new Set(values.filter((value) => value.length > 0)));
}

export function setGenuiControlValues(
  key: string,
  controlId: string,
  values: readonly string[],
): void {
  const next = normalizeValues(values);
  const current = selections.get(key) ?? {};
  const previous = current[controlId] ?? [];
  if (
    previous.length === next.length &&
    previous.every((value, index) => value === next[index])
  ) {
    return;
  }
  if (next.length === 0) {
    const rest = { ...current };
    delete rest[controlId];
    if (Object.keys(rest).length === 0) selections.delete(key);
    else selections.set(key, rest);
  } else {
    selections.set(key, { ...current, [controlId]: next });
  }
  snapshots.delete(key);
  notify();
}

export function clearGenuiBlockSelections(key: string): void {
  if (!selections.has(key)) return;
  selections.delete(key);
  snapshots.delete(key);
  notify();
}

/** 清空一条回答下所有块的选择（前缀匹配 `messageKey:`）。 */
export function clearGenuiAnswerSelections(messageKey: string): void {
  const prefix = `${messageKey}:`;
  let changed = false;
  for (const key of Array.from(selections.keys())) {
    if (key.startsWith(prefix)) {
      selections.delete(key);
      snapshots.delete(key);
      changed = true;
    }
  }
  if (changed) notify();
}

/** 发送成功后按已提交引用精确清空对应卡片选择。 */
export function clearGenuiSelectionsForReferences(
  references: readonly AgentReferenceItem[],
): void {
  let changed = false;
  for (const reference of references) {
    if (reference.type !== "ui_selection") continue;
    const key = genuiBlockKey(
      reference.target.message_id,
      reference.target.block_index,
    );
    if (selections.delete(key)) {
      snapshots.delete(key);
      changed = true;
    }
  }
  if (changed) notify();
}

export function useGenuiSelections(key: string): GenuiSelectionMap {
  return useSyncExternalStore(
    subscribe,
    () => snapshotOf(key),
    () => snapshotOf(key),
  );
}

/** 控件可读名称（引用 chip 标题）。 */
export function genuiControlLabel(control: GenuiControlNode): string {
  if (control.type === "ChoiceGroup") return control.label ?? "选择";
  return control.label ?? "日期";
}

/** 控件已选值的人类可读摘要（引用 chip 副标题）。 */
export function genuiControlValuesLabel(
  control: GenuiControlNode,
  values: readonly string[],
): string {
  if (control.type === "ChoiceGroup") {
    const labels = values.map(
      (value) =>
        control.options.find((option) => option.value === value)?.label ?? value,
    );
    return labels.join("、");
  }
  return values[0] ?? "";
}

type UiSelectionTarget = Extract<
  AgentReferenceItem,
  { type: "ui_selection" }
>["target"];

/** 同源引用身份：同一消息/块/控件的旧引用应被新值替换。 */
export function uiSelectionTargetKey(target: UiSelectionTarget): string {
  return `${target.message_id}:${target.block_index}:${target.control_id}`;
}

export interface UiSelectionBuildParams {
  /** 已提交 assistant 条目的 entry_id。 */
  messageId: string;
  /** 该条目内容版本（复用 source_version 语义）。 */
  revisionId: string;
  blockIndex: number;
  block: ValidatedGenuiBlock;
  controlIds: readonly string[];
  selections: GenuiSelectionMap;
}

/**
 * 把一张卡片的选择构造成可提交的 ui_selection 引用。
 * 同一控件产生一条引用；values 保持控件语义（单选 1 个、多选多个、日期 1 个）。
 */
export function buildUiSelectionReferences({
  messageId,
  revisionId,
  blockIndex,
  block,
  controlIds,
  selections: current,
}: UiSelectionBuildParams): ComposerReference[] {
  const references: ComposerReference[] = [];
  for (const controlId of controlIds) {
    const control = block.controls.get(controlId);
    if (!control) continue;
    const values = current[controlId] ?? [];
    // 空选择也要进入队列：ChatInput 把「同一来源的空值引用」当成撤销信号，
    // 删除该控件此前加入输入框的草稿 chip（例如用户清空多选后再次“加入输入框”）。
    references.push({
      id: newReferenceId(),
      type: "ui_selection",
      target: {
        message_id: messageId,
        revision_id: revisionId,
        block_index: blockIndex,
        control_id: controlId,
        values: [...values],
      },
      title: genuiControlLabel(control),
      subtitle: genuiControlValuesLabel(control, values),
    });
  }
  return references;
}
