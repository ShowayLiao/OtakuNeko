"use client";

import { useCallback, useEffect, useRef, type KeyboardEvent } from "react";
import { MessageSquare } from "lucide-react";
import styles from "./Composer.module.css";

const MIN_TEXTAREA_HEIGHT = 22;
const MAX_TEXTAREA_HEIGHT = 120;

interface AnnotationEditorProps {
  value: string;
  onChange: (value: string) => void;
  /** 按 Enter 或点击“完成”时调用；缺省时 Enter 只换行。 */
  onSubmit?: () => void;
  /** 详情自动展开时聚焦评论框，用户可直接输入并回车完成。 */
  autoFocus?: boolean;
  /** 可访问名称；历史只读态不会渲染本组件。 */
  ariaLabel?: string;
}

/**
 * 单层边框的评论编辑器：外层容器承担边框/圆角/聚焦状态，内部 textarea
 * 不绘制第二层边框，高度随内容自动增减（超过上限后内部滚动）。
 */
export default function AnnotationEditor({
  value,
  onChange,
  onSubmit,
  autoFocus = false,
  ariaLabel = "引用评论",
}: AnnotationEditorProps) {
  const fieldRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const resize = useCallback(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(
      Math.max(textarea.scrollHeight, MIN_TEXTAREA_HEIGHT),
      MAX_TEXTAREA_HEIGHT,
    )}px`;
  }, []);

  // 输入、已有评论回填、切换引用（父级 key 变化会重挂载）后重新计算高度。
  useEffect(() => {
    resize();
  }, [resize, value]);

  // 容器宽度变化会改变折行数，需要重新计算高度。
  useEffect(() => {
    const field = fieldRef.current;
    if (!field || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => resize());
    observer.observe(field);
    return () => observer.disconnect();
  }, [resize]);

  // 自动唤起详情时把光标放到评论末尾，用户接着按 Enter 即可完成。
  useEffect(() => {
    if (!autoFocus) return;
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.focus();
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);
  }, [autoFocus]);

  // 评论里的 Enter 默认换行；提供完成回调时，Enter 提交并收起，Shift+Enter 保留换行。
  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter") return;
    // 不冒泡到聊天框的发送逻辑。
    event.stopPropagation();
    if (
      !onSubmit ||
      event.shiftKey ||
      event.nativeEvent.isComposing ||
      event.keyCode === 229
    ) {
      return;
    }
    event.preventDefault();
    onSubmit();
  };

  return (
    <div ref={fieldRef} className={styles.annotationField}>
      <MessageSquare
        size={15}
        className={styles.annotationFieldIcon}
        aria-hidden="true"
      />
      <textarea
        ref={textareaRef}
        className={styles.annotationFieldTextarea}
        aria-label={ariaLabel}
        placeholder="添加评论（可选）..."
        rows={1}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
      />
      {onSubmit && (
        <button
          type="button"
          className={styles.annotationDone}
          title="完成（Enter）"
          onClick={onSubmit}
        >
          完成
        </button>
      )}
    </div>
  );
}
