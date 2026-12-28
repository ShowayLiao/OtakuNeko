/**
 * NekoMeow 新手引导动效工具（Web Animations API）：
 * - 对齐 NekoMeow.html 的猫咪跨幕 FLIP 飞行、旧幕离场克隆与错峰入场；
 * - 在 `prefers-reduced-motion: reduce` 或 jsdom（无 `Element.prototype.animate`）下安全退化为空操作。
 */

export const ONBOARDING_MOTION_EASING = "cubic-bezier(.22, .78, .21, 1)";

export function animateElement(
  el: Element | null | undefined,
  frames: Keyframe[],
  duration: number,
  delay = 0,
  reducedMotion = false,
  fill: FillMode = "backwards",
): Animation | null {
  if (!el || reducedMotion) return null;
  if (typeof el.animate !== "function") return null;
  try {
    return el.animate(frames, {
      duration,
      delay,
      easing: ONBOARDING_MOTION_EASING,
      fill,
    });
  } catch {
    return null;
  }
}

export function enterElement(
  el: Element | null | undefined,
  dy: number,
  duration: number,
  delay = 0,
  reducedMotion = false,
): Animation | null {
  return animateElement(
    el,
    [
      { opacity: 0, transform: `translateY(${dy}px)` },
      { opacity: 1, transform: "none" },
    ],
    duration,
    delay,
    reducedMotion,
    "backwards",
  );
}

/**
 * 克隆离场幕次 DOM 固定在原视口位置淡出滑走，同时隐藏克隆体里的猫咪（由新幕猫咪承担 FLIP 飞行）。
 * 返回清理函数，供卸载或取消时立刻移除克隆体。
 */
export function spawnOutgoingStageClone(
  stageEl: HTMLElement | null | undefined,
  direction: "up" | "down",
  reducedMotion = false,
): (() => void) | null {
  if (!stageEl || reducedMotion || typeof document === "undefined") return null;
  if (typeof stageEl.animate !== "function") return null;
  const rect = stageEl.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;

  const clone = stageEl.cloneNode(true) as HTMLElement;
  const clonedCat = clone.querySelector<HTMLElement>("[data-onboarding-cat]");
  if (clonedCat) {
    clonedCat.style.visibility = "hidden";
  }
  clone.setAttribute("aria-hidden", "true");
  clone.inert = true;
  Object.assign(clone.style, {
    position: "fixed",
    pointerEvents: "none",
    left: `${rect.left}px`,
    top: `${rect.top}px`,
    width: `${rect.width}px`,
    height: `${rect.height}px`,
    margin: "0",
    zIndex: "25",
  });
  document.body.appendChild(clone);

  const dy = direction === "down" ? 32 : -30;
  animateElement(
    clone,
    [
      { opacity: 1, transform: "none" },
      { opacity: 0, transform: `translateY(${dy}px) scale(.96)` },
    ],
    300,
    0,
    false,
    "both",
  );

  const timer = window.setTimeout(() => {
    clone.remove();
  }, 320);

  return () => {
    window.clearTimeout(timer);
    clone.remove();
  };
}

/**
 * 计算新旧猫咪位置与尺寸差，执行 750ms FLIP 飞行过渡（Act 1 居中 108px ↔ Act 2 头像 48px ↔ Act 3 居中 108px）。
 */
export function animateCatFlip(
  catEl: HTMLElement | null | undefined,
  oldRect: DOMRect | null | undefined,
  reducedMotion = false,
): Animation | null {
  if (!catEl || !oldRect || reducedMotion) return null;
  const nextRect = catEl.getBoundingClientRect();
  if (oldRect.width <= 0 || nextRect.width <= 0) return null;

  const dx = oldRect.left - nextRect.left + (oldRect.width - nextRect.width) / 2;
  const dy = oldRect.top - nextRect.top + (oldRect.height - nextRect.height) / 2;
  const scale = oldRect.width / nextRect.width;

  return animateElement(
    catEl,
    [
      { transform: `translate(${dx}px, ${dy}px) scale(${scale})` },
      { transform: "none" },
    ],
    750,
    0,
    false,
    "backwards",
  );
}
