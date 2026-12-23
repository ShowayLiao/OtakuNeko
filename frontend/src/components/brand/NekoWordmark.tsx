"use client";

import { useId, useMemo, type CSSProperties } from "react";
import {
  NEKO_WORDMARK_MOTION,
  NEKO_WORDMARK_STATIC,
  type NekoPlayMode,
} from "./nekoAssets";
import { NEKO_WORDMARK_CHASE, NEKO_WORDMARK_WAVE } from "./nekoWordmarkMotion";
import { NEKO_WORDMARK_ORBIT } from "./nekoWordmarkOrbit";
import { scopeSvgMarkup } from "./NekoMascot";

export type NekoWordmarkVariant = "default" | "orbit" | "chase" | "wave";

export interface NekoWordmarkProps {
  /** 播放方式：loop 无限循环（默认）、once 单次、still 静态。 */
  play?: NekoPlayMode;
  /** 动态变体：default 经典字标动效，orbit 运行中转环，chase 轻弹，wave 字浪。 */
  variant?: NekoWordmarkVariant;
  paused?: boolean;
  /** 字标高度（CSS 像素），宽度按 874:158 原始比例自动计算。 */
  height?: number;
  className?: string;
  style?: CSSProperties;
  decorative?: boolean;
  label?: string;
  testId?: string;
}

const WORDMARK_ASPECT = "874 / 158";

const WORDMARK_MOTION_SOURCES: Record<NekoWordmarkVariant, string> = {
  default: NEKO_WORDMARK_MOTION,
  orbit: NEKO_WORDMARK_ORBIT,
  chase: NEKO_WORDMARK_CHASE,
  wave: NEKO_WORDMARK_WAVE,
};

export function NekoWordmark({
  play = "loop",
  variant = "default",
  paused = false,
  height = 24,
  className = "",
  style,
  decorative = false,
  label = "NekoMeow",
  testId,
}: NekoWordmarkProps) {
  const reactId = useId();

  const markup = useMemo(() => {
    const source =
      play === "still" ? NEKO_WORDMARK_STATIC : WORDMARK_MOTION_SOURCES[variant];
    return scopeSvgMarkup(source, `nmw-${reactId}`, decorative, label);
  }, [decorative, label, play, reactId, variant]);

  const inlineStyle: CSSProperties = {
    display: "inline-flex",
    alignItems: "center",
    flexShrink: 0,
    height,
    aspectRatio: WORDMARK_ASPECT,
    lineHeight: 0,
    ["--nm-repeat" as string]: play === "once" ? "1" : "infinite",
    ["--nm-state" as string]: paused ? "paused" : "running",
    ...style,
  };

  return (
    <span
      className={className}
      data-neko-wordmark={play}
      data-neko-wordmark-variant={play === "still" ? "static" : variant}
      data-testid={testId}
      style={inlineStyle}
      dangerouslySetInnerHTML={{ __html: markup }}
    />
  );
}
