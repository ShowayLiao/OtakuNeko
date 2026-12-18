import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { ANTD_MOTION, EASING, MOTION, RADIUS, SPACE, Z_INDEX } from "./tokens";

// CSS 侧的权威定义，必须与 tokens.ts 同值。支持从 frontend/ 或仓库根运行。
const candidates = [
  resolve(process.cwd(), "src/app/design-tokens.css"),
  resolve(process.cwd(), "frontend/src/app/design-tokens.css"),
];
const cssPath = candidates.find((candidate) => existsSync(candidate)) ?? candidates[0];
const css = readFileSync(cssPath, "utf8");

function cssVar(name: string): string {
  const match = css.match(new RegExp(`--${name}:\\s*([^;]+);`));
  if (!match) throw new Error(`missing design token --${name} in ${cssPath}`);
  return match[1].trim();
}

describe("design tokens", () => {
  it("CSS 与 TS 的动效时长一致", () => {
    expect(cssVar("ds-motion-fast")).toBe(MOTION.fast);
    expect(cssVar("ds-motion-base")).toBe(MOTION.base);
    expect(cssVar("ds-motion-panel")).toBe(MOTION.panel);
    expect(cssVar("ds-motion-slow")).toBe(MOTION.slow);
    expect(cssVar("ds-motion-emphasis")).toBe(MOTION.emphasis);
  });

  it("CSS 与 TS 的缓动一致", () => {
    expect(cssVar("ds-ease-standard")).toBe(EASING.standard);
    expect(cssVar("ds-ease-out")).toBe(EASING.out);
    expect(cssVar("ds-ease-in-out")).toBe(EASING.inOut);
  });

  it("AntD 动效 token 由同一组时长派生", () => {
    const toSeconds = (value: string) => `${Number.parseFloat(value) / 1000}s`;
    expect(ANTD_MOTION.fast).toBe(toSeconds(MOTION.fast));
    expect(ANTD_MOTION.mid).toBe(toSeconds(MOTION.base));
    expect(ANTD_MOTION.slow).toBe(toSeconds(MOTION.slow));
    expect(ANTD_MOTION.easeOut).toBe(EASING.out);
    expect(ANTD_MOTION.easeInOut).toBe(EASING.inOut);
  });

  it("CSS 与 TS 的圆角/间距/层级一致", () => {
    for (const [key, value] of Object.entries(RADIUS)) {
      expect(cssVar(`ds-radius-${key}`)).toBe(`${value}px`);
    }
    for (const [key, value] of Object.entries(SPACE)) {
      expect(cssVar(`ds-space-${key}`)).toBe(`${value}px`);
    }
    for (const [key, value] of Object.entries(Z_INDEX)) {
      expect(cssVar(`ds-z-${key}`)).toBe(String(value));
    }
  });

  it("暗色覆盖块存在", () => {
    expect(css).toContain(':root[data-appearance="dark"]');
  });
});
