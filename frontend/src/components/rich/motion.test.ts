import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

function readStyle(relativeToTestFile: string): string {
  return readFileSync(
    fileURLToPath(new URL(relativeToTestFile, import.meta.url)),
    "utf8",
  );
}

const componentsCss = readStyle("./styles/components.css");
const baseCss = readStyle("./styles/base.css");

describe("rich 动效偏好 / reduced-motion CSS 守卫", () => {
  it("reduced-motion 下 media-card hover 不再位移，图片淡入和骨架/弹窗动画关闭", () => {
    const reduceIndex = componentsCss.lastIndexOf("@media (prefers-reduced-motion: reduce)");
    expect(reduceIndex).toBeGreaterThan(-1);
    const reduceBlock = componentsCss.slice(reduceIndex);
    expect(reduceBlock).toContain(".rich-image__img");
    expect(reduceBlock).toContain(":root:not([data-genui-animations=\"off\"]) .rich-media-card:hover");
    expect(reduceBlock).toMatch(/transform:\s*none;/);
    expect(reduceBlock).toMatch(/box-shadow:\s*var\(--rich-shadow\);/);
  });

  it("animations=off 关闭媒体卡/图片/choice/add 按钮的过渡与 hover 位移", () => {
    const offImageIndex = componentsCss.indexOf(
      ":root[data-genui-animations=\"off\"] .rich-image__img",
    );
    expect(offImageIndex).toBeGreaterThan(-1);
    expect(componentsCss.slice(offImageIndex, offImageIndex + 140)).toContain("transition: none;");
    expect(componentsCss).toContain(":root[data-genui-animations=\"off\"] .rich-media-card:hover");
    expect(componentsCss).toMatch(
      /:root\[data-genui-animations="off"\] \.rich-media-card \{[^}]*transition: none;/,
    );
    const baseOff = baseCss.indexOf(":root[data-genui-animations=\"off\"]");
    expect(baseOff).toBeGreaterThan(-1);
    const offRules = baseCss.slice(baseOff);
    expect(offRules).toContain(".rich-choice-option");
    expect(offRules).toContain(".rich-add-to-composer");
    expect(offRules).toContain("transition: none;");
    expect(offRules).toMatch(/transform:\s*none;/);
  });
});
