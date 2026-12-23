"use client";

import { useId, useMemo, type CSSProperties } from "react";
import {
  NEKO_ACTIONS,
  resolveNekoActionId,
  type NekoActionKey,
  type NekoPlayMode,
} from "./nekoAssets";

export interface NekoMascotProps {
  /** 动作编号（"01"–"28"）或语义别名（如 "tilt"、"think"、"sync"）。 */
  action?: NekoActionKey;
  /** 播放方式：loop 循环、once 单次、still 静态（默认使用素材自身建议模式）。 */
  play?: NekoPlayMode;
  /** 暂停当前动画帧。 */
  paused?: boolean;
  /** 渲染尺寸（CSS 像素，正方形）。 */
  size?: number;
  className?: string;
  style?: CSSProperties;
  /** 纯装饰用途时设为 true，对读屏器隐藏。 */
  decorative?: boolean;
  /** 覆盖默认无障碍标签。 */
  label?: string;
  testId?: string;
}

/**
 * 重写内联 SVG 的 id 与 url(#...) 引用，避免同页渲染多个相同动作时
 * 发生 <clipPath> ID 冲突导致裁切失效；同时让根节点随父容器缩放。
 */
export function scopeSvgMarkup(
  rawSvg: string,
  prefix: string,
  decorative: boolean,
  label?: string,
): string {
  const safePrefix = prefix.replace(/[^a-zA-Z0-9_-]/g, "");
  const ids = new Set<string>();
  rawSvg.replace(/\bid="([^"]+)"/g, (_, id: string) => {
    ids.add(id);
    return "";
  });

  let svg = rawSvg;
  for (const id of ids) {
    const scoped = `${safePrefix}-${id}`;
    svg = svg
      .replaceAll(`id="${id}"`, `id="${scoped}"`)
      .replaceAll(`url(#${id})`, `url(#${scoped})`);
  }

  // 移除固定宽高像素值，让外层容器严格控制显示尺寸。
  svg = svg.replace(
    /<svg\b([^>]*?)\swidth="[^"]*"\sheight="[^"]*"/,
    '<svg$1 width="100%" height="100%"',
  );

  if (decorative) {
    svg = svg.replace(/\srole="img"/, "").replace(/\saria-label="[^"]*"/, "");
    svg = svg.replace("<svg ", '<svg aria-hidden="true" focusable="false" ');
  } else if (label) {
    const escaped = label.replace(/&/g, "&amp;").replace(/"/g, "&quot;");
    if (/aria-label="[^"]*"/.test(svg)) {
      svg = svg.replace(/aria-label="[^"]*"/, `aria-label="${escaped}"`);
    } else {
      svg = svg.replace("<svg ", `<svg aria-label="${escaped}" `);
    }
    svg = svg.replace(/<title>[^<]*<\/title>/, `<title>${escaped}</title>`);
  }

  return svg;
}

export function NekoMascot({
  action = "01",
  play,
  paused = false,
  size = 36,
  className = "",
  style,
  decorative = false,
  label,
  testId,
}: NekoMascotProps) {
  const reactId = useId();
  const asset = NEKO_ACTIONS[resolveNekoActionId(action)];
  const resolvedPlay: NekoPlayMode = play ?? asset.play;

  const markup = useMemo(() => {
    const source = resolvedPlay === "still" ? asset.static : asset.animated;
    return scopeSvgMarkup(source, `nm-${reactId}`, decorative, label);
  }, [asset.animated, asset.static, decorative, label, reactId, resolvedPlay]);

  const inlineStyle: CSSProperties = {
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    flexShrink: 0,
    width: size,
    height: size,
    lineHeight: 0,
    ["--nm-repeat" as string]: resolvedPlay === "once" ? "1" : "infinite",
    ["--nm-state" as string]: paused ? "paused" : "running",
    ...style,
  };

  return (
    <span
      className={className}
      data-neko-action={asset.id}
      data-neko-play={resolvedPlay}
      data-testid={testId}
      style={inlineStyle}
      dangerouslySetInnerHTML={{ __html: markup }}
    />
  );
}
