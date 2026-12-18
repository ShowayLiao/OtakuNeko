/**
 * F3/F6 — TypeScript 侧的共享设计令牌。
 *
 * CSS 侧的权威定义在 `src/app/design-tokens.css`：动效、圆角、间距与层级数值
 * 两处必须一致，由 `tokens.test.ts` 断言。AntD 的 motion token 使用秒值，
 * 因此单独派生 ANTD_MOTION，不直接复用 CSS 的毫秒字符串。
 */

export const MOTION = {
  fast: "120ms",
  base: "160ms",
  panel: "200ms",
  slow: "240ms",
  emphasis: "300ms",
} as const;

export const EASING = {
  standard: "cubic-bezier(0.4, 0, 0.2, 1)",
  out: "cubic-bezier(0.2, 0.7, 0.2, 1)",
  inOut: "cubic-bezier(0.65, 0, 0.35, 1)",
} as const;

export const RADIUS = {
  sm: 8,
  md: 10,
  lg: 12,
  xl: 16,
  card: 22,
  pill: 999,
} as const;

export const SPACE = {
  1: 4,
  2: 8,
  3: 12,
  4: 16,
  5: 20,
  6: 24,
  7: 28,
  8: 32,
} as const;

export const Z_INDEX = {
  base: 0,
  sticky: 10,
  header: 20,
  overlay: 30,
  modal: 1000,
  popover: 1050,
  toast: 1100,
} as const;

/** AntD ConfigProvider 的 motion token（秒值）。 */
export const ANTD_MOTION = {
  fast: "0.12s",
  mid: "0.16s",
  slow: "0.24s",
  easeOut: EASING.out,
  easeInOut: EASING.inOut,
} as const;

/** 与 `--ds-transition-control` 等价，供内联 style 使用。 */
export const TRANSITION_CONTROL = [
  `color ${MOTION.fast} ${EASING.standard}`,
  `background-color ${MOTION.fast} ${EASING.standard}`,
  `border-color ${MOTION.fast} ${EASING.standard}`,
  `box-shadow ${MOTION.fast} ${EASING.standard}`,
].join(", ");
