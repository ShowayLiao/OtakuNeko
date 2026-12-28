"use client";

import { useId, useMemo, type CSSProperties } from "react";
import { NEKO_ACTIONS } from "@/components/brand";
import { scopeSvgMarkup } from "@/components/brand/NekoMascot";

export interface SettingsPawsCatProps {
  /** 是否播放一轮眨眼、歪头与交替抬爪（约 4.4s）；默认静止。 */
  playing?: boolean;
  /** 递增以在重复悬停/聚焦时重新播放一轮。 */
  playKey?: number;
  /** 系统减少动态效果偏好（由调用方或 CSS 媒体查询兜底）。 */
  reducedMotion?: boolean;
  className?: string;
  style?: CSSProperties;
  testId?: string;
}

/**
 * 侧栏选中态「趴趴」猫装饰（复用仓库 `03-Paws.svg` 素材）。
 *
 * 按 #60 规范裁剪：
 * - 移除方形底板、星星、原图横栏与外框；
 * - 保留白色猫脸、原五官与两只前爪，猫脸加主题色轮廓（跟随 `--nm-edge`）；
 * - 脸在选中栏底边以上，前爪跨越选中栏底边约 4px；
 * - 默认静止，悬停/键盘聚焦播放最多一轮（4.4s），尊重 `prefers-reduced-motion`；
 * - `pointer-events: none`、`aria-hidden="true"`、不入焦点序。
 */
export function stripPawsTileMarkup(rawSvg: string): string {
  let svg = rawSvg;

  // 裁剪到猫耳顶至前爪底（228x190 严格对应 30x25 的 1.2:1 比例，底边 y=209 距底 ~3.8px）。
  svg = svg
    .replace('viewBox="0 0 256 256"', 'viewBox="14 48 228 190" overflow="visible"')
    .replace(
      /<clipPath id="nm03-(?:tile|still)">[\s\S]*?<\/clipPath>/,
      '<clipPath id="nm03-head-clip"><rect x="-20" y="0" width="296" height="209"/></clipPath>',
    )
    // 移除蓝色圆角底板。
    .replace(/<path fill="#2C70FF"[^>]*\/>/, "")
    // 移除星星（动画版为 <g class="nm03-spark">，静态版为单个 <path fill="#FFE28C">）。
    .replace(/<g class="nm03-spark">[\s\S]*?<\/g>/, "")
    .replace(/<path fill="#FFE28C"[^>]*\/>/, "")
    // 移除横栏底板与外框描边。
    .replace(/<path fill="#B7D8FF"[^>]*\/>/, "")
    .replace(
      /<path fill="none" stroke="#20212B" stroke-width="5" opacity="\.10"[^>]*\/>/,
      "",
    )
    // 解除外层方形裁切，让前爪自然跨越选中栏底边。
    .replace(/\sclip-path="url\(#nm03-(?:tile|still)\)"/, "")
    // 猫脸白色填充保留，补齐主题色轮廓（30×25px 下 1 CSS px ≈ 7.6 SVG 单位；
    // 配合 scale(0.81) 与 paint-order="stroke"，stroke-width="22" 外露轮廓约 1.17px）。
    .replace(
      '<path fill="#FFFFFF" d="M-125 240',
      '<path fill="#FFFFFF" stroke="#1B4EC2" style="stroke:var(--nm-edge,var(--ds-accent-text,#1B4EC2))" stroke-width="22" stroke-linejoin="round" paint-order="stroke" d="M-125 240',
    )
    // 同步加粗左右前爪蓝色轮廓（动画版与静态版通用；配合 scale(0.92) 与 paint-order="stroke"，
    // stroke-width="18" 外露轮廓约 1.09px，与猫脸轮廓视觉一致并跟随主题色）。
    .replace(
      /(<rect\b[^>]*fill="#FFFFFF"[^>]*stroke="#1B4EC2"[^>]*?)style="stroke:var\(--nm-edge,#1B4EC2\)"\s+stroke-width="8"(\s*\/>)/g,
      '$1style="stroke:var(--nm-edge,var(--ds-accent-text,#1B4EC2))" stroke-width="18" paint-order="stroke"$2',
    );

  // 将猫脸裁切在 y=209 选中栏底边以上，前爪保持未裁切以搭在底边上。
  if (svg.includes('<g class="nm03-head">')) {
    svg = svg.replace(
      '<g class="nm03-head">',
      '<g class="nm03-head" clip-path="url(#nm03-head-clip)">',
    );
  } else {
    svg = svg.replace(
      '<g transform="translate(128 148) rotate(0) scale(0.81)">',
      '<g clip-path="url(#nm03-head-clip)"><g transform="translate(128 148) rotate(0) scale(0.81)">',
    );
    svg = svg.replace(
      /(\s*<g transform="translate\(67 211\))/,
      "</g>$1",
    );
  }

  return svg;
}

export function SettingsPawsCat({
  playing = false,
  playKey = 0,
  reducedMotion = false,
  className = "",
  style,
  testId = "settings-active-paws",
}: SettingsPawsCatProps) {
  const reactId = useId();
  const shouldAnimate = playing && !reducedMotion;

  const markup = useMemo(() => {
    const asset = NEKO_ACTIONS["03"];
    const source = shouldAnimate ? asset.animated : asset.static;
    const stripped = stripPawsTileMarkup(source);
    return scopeSvgMarkup(stripped, `nmp-${reactId}`, true);
  }, [reactId, shouldAnimate]);

  const inlineStyle: CSSProperties = {
    position: "absolute",
    right: 15,
    bottom: -4,
    width: 30,
    height: 25,
    lineHeight: 0,
    pointerEvents: "none",
    userSelect: "none",
    ["--nm-repeat" as string]: "1",
    ["--nm-state" as string]: shouldAnimate ? "running" : "paused",
    ...style,
  };

  return (
    <span
      key={shouldAnimate ? `play-${playKey}` : "idle"}
      aria-hidden="true"
      data-testid={testId}
      data-neko-action="03"
      data-playing={shouldAnimate ? "true" : "false"}
      className={className}
      style={inlineStyle}
      dangerouslySetInnerHTML={{ __html: markup }}
    />
  );
}
