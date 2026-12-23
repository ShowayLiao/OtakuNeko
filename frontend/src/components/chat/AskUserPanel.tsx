"use client";

import { useMemo, useState } from "react";
import { Button } from "antd";
import { Check } from "lucide-react";
import { NekoMascot } from "@/components/brand";
import type {
  PendingQuestion,
  PendingQuestionAnswer,
  PendingQuestionItem,
} from "@/services/agent/client";
import { InteractionPanel } from "./InteractionPanel";
import styles from "./AskUserPanel.module.css";

export interface AskUserPanelProps {
  question: PendingQuestion;
  submitting?: boolean;
  error?: string | null;
  onSubmit: (answers: PendingQuestionAnswer[]) => void;
}

interface ItemState {
  optionId?: string;
  optionIds?: string[];
  text?: string;
}

const toItems = (question: PendingQuestion): PendingQuestionItem[] => {
  if (question.questions?.length) return question.questions;
  // Legacy single-question projection.
  if (question.kind && question.question) {
    return [
      {
        question_id: question.question_id,
        question: question.question,
        kind: question.kind,
        options: question.options ?? [],
        required: true,
        allow_custom: false,
      },
    ];
  }
  return [];
};

const hasContent = (item: PendingQuestionItem, state: ItemState | undefined) => {
  if (!state) return false;
  if (item.kind === "text") return Boolean(state.text?.trim());
  return Boolean(state.optionId) || Boolean(state.optionIds?.length) || Boolean(state.text?.trim());
};

const buildAnswer = (
  item: PendingQuestionItem,
  state: ItemState,
): PendingQuestionAnswer | null => {
  const custom = item.allow_custom ? state.text?.trim() : undefined;
  if (item.kind === "text") {
    const text = state.text?.trim();
    if (!text) return null;
    return { question_id: item.question_id, kind: "text", text };
  }
  if (item.kind === "multi_choice") {
    const optionIds = state.optionIds ?? [];
    if (!optionIds.length && !custom) return null;
    return {
      question_id: item.question_id,
      kind: "multi_choice",
      ...(optionIds.length ? { option_ids: optionIds } : {}),
      ...(custom ? { text: custom } : {}),
    };
  }
  if (!state.optionId && !custom) return null;
  return {
    question_id: item.question_id,
    kind: "choice",
    ...(state.optionId ? { option_id: state.optionId } : {}),
    ...(custom ? { text: custom } : {}),
  };
};

export const AskUserPanel = ({
  question,
  submitting = false,
  error,
  onSubmit,
}: AskUserPanelProps) => {
  const items = useMemo(() => toItems(question), [question]);
  const [index, setIndex] = useState(0);
  const [states, setStates] = useState<Record<string, ItemState>>({});

  const current = items[index];
  const currentState = current ? states[current.question_id] : undefined;

  const updateState = (itemId: string, patch: Partial<ItemState>) => {
    setStates((previous) => ({
      ...previous,
      [itemId]: { ...previous[itemId], ...patch },
    }));
  };

  const currentValid = current ? !current.required || hasContent(current, currentState) : false;
  const requiredSatisfied = items.every(
    (item) => !item.required || hasContent(item, states[item.question_id]),
  );
  const last = index === items.length - 1;
  const canSubmit = !submitting && requiredSatisfied;

  const handleSubmit = () => {
    if (!canSubmit) return;
    const answers = items
      .map((item) => {
        const state = states[item.question_id];
        return state ? buildAnswer(item, state) : null;
      })
      .filter((answer): answer is PendingQuestionAnswer => answer !== null);
    onSubmit(answers);
  };

  const questionLabelId = current
    ? `ask-user-question-${question.question_id}-${current.question_id}`
    : undefined;

  return (
    <InteractionPanel
      ariaLabel="Agent 提问"
      testId="ask-user-card"
      busy={submitting}
      icon={<NekoMascot action="ask" play="still" size={36} decorative />}
      title="等你回答问题"
      headerAside={
        items.length > 1 ? (
          <span className={styles.progressLabel} data-testid="ask-user-progress">
            {index + 1} / {items.length}
          </span>
        ) : undefined
      }
      footerLeft={
        items.length > 1 && index > 0 ? (
          <Button
            className={styles.secondary}
            autoInsertSpace={false}
            disabled={submitting}
            onClick={() => setIndex((value) => Math.max(0, value - 1))}
          >
            上一题
          </Button>
        ) : undefined
      }
      footerRight={
        items.length > 1 && !last ? (
          <Button
            type="primary"
            className={styles.primary}
            autoInsertSpace={false}
            disabled={submitting || !currentValid}
            onClick={() => setIndex((value) => Math.min(items.length - 1, value + 1))}
          >
            下一题
          </Button>
        ) : (
          <Button
            type="primary"
            className={styles.primary}
            autoInsertSpace={false}
            data-testid="ask-user-submit"
            loading={submitting}
            disabled={!canSubmit}
            onClick={handleSubmit}
          >
            {items.length > 1 ? "提交回答" : "继续"}
          </Button>
        )
      }
    >
      {current ? (
        <>
          {items.length > 1 && (
            <div className={styles.progressTrack} aria-hidden="true">
              {items.map((item, itemIndex) => (
                <span
                  key={item.question_id}
                  className={`${styles.progressSegment} ${
                    itemIndex <= index ? styles.progressSegmentDone : ""
                  }`}
                />
              ))}
            </div>
          )}
          <p className={styles.question} id={questionLabelId}>
            {current.question}
          </p>
          {current.kind === "text" ? (
            <textarea
              aria-label="回答内容"
              className={styles.textarea}
              value={currentState?.text ?? ""}
              rows={2}
              maxLength={1000}
              disabled={submitting}
              placeholder="输入你的回答..."
              onChange={(event) =>
                updateState(current.question_id, { text: event.target.value })
              }
            />
          ) : (
            <div
              className={styles.options}
              role={current.kind === "multi_choice" ? "group" : "radiogroup"}
              aria-labelledby={questionLabelId}
            >
              {current.options.map((option, optionIndex) => {
                const selected =
                  current.kind === "multi_choice"
                    ? Boolean(currentState?.optionIds?.includes(option.option_id))
                    : currentState?.optionId === option.option_id;
                return (
                  <button
                    key={option.option_id}
                    type="button"
                    role={current.kind === "multi_choice" ? "checkbox" : "radio"}
                    aria-checked={selected}
                    aria-label={option.label}
                    className={`${styles.option} ${selected ? styles.optionSelected : ""}`}
                    disabled={submitting}
                    onClick={() => {
                      if (current.kind === "multi_choice") {
                        const existing = currentState?.optionIds ?? [];
                        updateState(current.question_id, {
                          optionIds: existing.includes(option.option_id)
                            ? existing.filter((id) => id !== option.option_id)
                            : [...existing, option.option_id],
                        });
                        return;
                      }
                      updateState(current.question_id, { optionId: option.option_id });
                    }}
                  >
                    <span className={styles.optionIndex} aria-hidden="true">
                      {optionIndex + 1}
                    </span>
                    <span className={styles.optionLabel}>{option.label}</span>
                    {selected && (
                      <Check
                        className={styles.optionCheck}
                        size={15}
                        strokeWidth={2.2}
                        aria-hidden="true"
                      />
                    )}
                  </button>
                );
              })}
            </div>
          )}
          {current.kind !== "text" && current.allow_custom && (
            <input
              className={styles.customInput}
              aria-label="其他回答"
              value={currentState?.text ?? ""}
              maxLength={1000}
              disabled={submitting}
              placeholder="其他（自行填写）"
              onChange={(event) =>
                updateState(current.question_id, { text: event.target.value })
              }
            />
          )}
        </>
      ) : null}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </InteractionPanel>
  );
};

export default AskUserPanel;
