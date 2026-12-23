/**
 * 主题色的单一配置源。
 *
 * 外观设置页与 LobeProvider 共用这里的 ID、名称、hex 和对比度计算，避免
 * 每个组件各自维护一份颜色表。持久化仍由调用方负责（设置接口 /
 * localStorage），这里只放纯数据与颜色工具。
 */

export interface ThemeColorOption {
  /** 写入设置与 localStorage 的值：antd 预设色名，或自定义 hex。 */
  value: string;
  /** 主题色的原始 hex。 */
  hex: string;
  /** 外观设置页常驻展示的主题名称。 */
  name: string;
}

/** 既有默认主题色，与 LobeProvider 的历史默认值一致。 */
export const DEFAULT_PRIMARY_COLOR = "#0072F5";

export const THEME_COLORS: readonly ThemeColorOption[] = [
  { value: "geekblue", hex: "#0072F5", name: "蕾姆蓝" },
  { value: "purple", hex: "#BD54C6", name: "初号机" },
  { value: "green", hex: "#78B885", name: "扎古绿" },
  { value: "orange", hex: "#F1AD63", name: "小埋橙" },
  { value: "gold", hex: "#EAB85E", name: "宫园薰金" },
  { value: "red", hex: "#F4416C", name: "助手红" },
  { value: "magenta", hex: "#E34BA9", name: "小圆粉" },
  { value: "volcano", hex: "#EC5E41", name: "明日香红" },
  { value: "#ffc0cb", hex: "#ffc0cb", name: "樱花粉" },
];

/** 预设色名到 hex 的映射（自定义色本身就以 hex 存储）。 */
const COLOR_KEY_TO_HEX: Readonly<Record<string, string>> = Object.fromEntries(
  THEME_COLORS.filter((option) => option.value !== option.hex).map((option) => [
    option.value,
    option.hex,
  ]),
);

const HEX_PATTERN = /^#(?:[\da-f]{3,4}|[\da-f]{6}|[\da-f]{8})$/i;

/** 把设置里的颜色值解析为 hex；未知值回退到默认主题色。 */
export function resolveThemeColorHex(color: string): string {
  if (HEX_PATTERN.test(color)) return color;
  return COLOR_KEY_TO_HEX[color] ?? DEFAULT_PRIMARY_COLOR;
}

/** 当前颜色值是否对应某个主题选项（预设色名与 hex 都算命中）。 */
export function isThemeColorActive(color: string, option: ThemeColorOption): boolean {
  return resolveThemeColorHex(color).toLowerCase() === option.hex.toLowerCase();
}

// --- WCAG 对比度工具：只为主题色挑选可读前景，不改变主题色本身。 ---

const WHITE = "#ffffff";
/** 浅色主题色上的深色前景；比正文的 #171717 略深，保证紫色系也达到 4.5:1。 */
const INK = "#111111";

function parseHex(hex: string): [number, number, number] {
  let value = hex.slice(1);
  if (value.length === 3 || value.length === 4) {
    value = value
      .slice(0, 3)
      .split("")
      .map((char) => char + char)
      .join("");
  } else if (value.length === 8) {
    value = value.slice(0, 6);
  }
  const numeric = Number.parseInt(value, 16);
  return [(numeric >> 16) & 0xff, (numeric >> 8) & 0xff, numeric & 0xff];
}

function linearize(channel: number): number {
  const value = channel / 255;
  return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(hex: string): number {
  const [red, green, blue] = parseHex(hex);
  return 0.2126 * linearize(red) + 0.7152 * linearize(green) + 0.0722 * linearize(blue);
}

/** WCAG 相对对比度；foreground / background 顺序不影响结果。 */
export function contrastRatio(foreground: string, background: string): number {
  const first = relativeLuminance(foreground);
  const second = relativeLuminance(background);
  const lighter = Math.max(first, second);
  const darker = Math.min(first, second);
  return (lighter + 0.05) / (darker + 0.05);
}

/** 在两色之间线性混色：amount = 0 返回 from，1 返回 to。 */
export function mixColor(from: string, to: string, amount: number): string {
  const start = parseHex(from);
  const end = parseHex(to);
  const channels = start.map((channel, index) =>
    Math.round(channel + (end[index] - channel) * amount),
  );
  return `#${channels.map((channel) => channel.toString(16).padStart(2, "0")).join("")}`;
}

/** 主题色背景上的文字/图标颜色：白色与近黑之间取对比度更高者。 */
export function accentForeground(hex: string): string {
  return contrastRatio(hex, WHITE) >= contrastRatio(hex, INK) ? WHITE : INK;
}

/** 普通页面背景上的强调文字颜色：逐级混色，直到达到 4.5:1。 */
export function accentTextColor(hex: string, background: string, minimum = 4.5): string {
  if (contrastRatio(hex, background) >= minimum) return hex;
  const target = relativeLuminance(background) > 0.5 ? "#000000" : "#ffffff";
  for (let amount = 0.05; amount < 1; amount += 0.05) {
    const candidate = mixColor(hex, target, amount);
    if (contrastRatio(candidate, background) >= minimum) return candidate;
  }
  return target;
}

/** 强调文字在 hover / active 时继续朝背景反方向偏移，保持可读。 */
export function shiftAccentText(textColor: string, background: string, amount: number): string {
  const target = relativeLuminance(background) > 0.5 ? "#000000" : "#ffffff";
  return mixColor(textColor, target, amount);
}

/** hex 转 rgba 字符串，用于焦点外圈等半透明强调色。 */
export function withAlpha(hex: string, alpha: number): string {
  const [red, green, blue] = parseHex(hex);
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}

// --- NekoMeow 吉祥物与字标保底对比度色板 ---

export interface NekoPalette {
  /** 图标圆角底板颜色（与白猫 #FFFFFF 至少保持 3.1:1 图形对比度）。 */
  primary: string;
  /** 配件/爪子描边色（比 primary 更深，保持层次）。 */
  edge: string;
  /** 浅色配件填充色。 */
  soft: string;
  /** 奶油黄星光强调色。 */
  star: string;
  /** 字标前半段 `neko` 墨色（随明暗切换）。 */
  ink: string;
  /** 字标后半段 `Meow` 主题色（保证相对页面表面可读）。 */
  word: string;
}

const NEKO_DEFAULT_STAR = "#FFE28C";
const NEKO_MIN_TILE_CONTRAST = 3.1;

function rgbToHsl(r: number, g: number, b: number): [number, number, number] {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h = 0;
  if (max === rn) h = (gn - bn) / d + (gn < bn ? 6 : 0);
  else if (max === gn) h = (bn - rn) / d + 2;
  else h = (rn - gn) / d + 4;
  return [h / 6, s, l];
}

function hslToHex(h: number, s: number, l: number): string {
  const hue2rgb = (p: number, q: number, t: number) => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  let r: number;
  let g: number;
  let b: number;
  if (s === 0) {
    r = g = b = l;
  } else {
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    r = hue2rgb(p, q, h + 1 / 3);
    g = hue2rgb(p, q, h);
    b = hue2rgb(p, q, h - 1 / 3);
  }
  const toHex = (value: number) =>
    Math.max(0, Math.min(255, Math.round(value * 255)))
      .toString(16)
      .padStart(2, "0");
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
}

/**
 * 为白猫底板保证图形对比度：色值已足够深时原样返回；
 * 偏浅或高明度暖色（如樱花粉、小埋橙、宫园薰金）保持色相逐级压低亮度，避免发灰。
 */
export function ensureNekoTileColor(hex: string, minimum = NEKO_MIN_TILE_CONTRAST): string {
  const normalized = resolveThemeColorHex(hex);
  if (contrastRatio(normalized, WHITE) >= minimum) return normalized;
  const [r, g, b] = parseHex(normalized);
  const [h, s, l] = rgbToHsl(r, g, b);
  // 对极浅高饱色适当保持饱和度，避免加深后褪成灰褐。
  const targetSat = s > 0.08 ? Math.max(s, 0.55) : s;
  for (let nextL = l - 0.02; nextL >= 0.1; nextL -= 0.02) {
    const candidate = hslToHex(h, targetSat, nextL);
    if (contrastRatio(candidate, WHITE) >= minimum) return candidate;
  }
  return "#20212b";
}

/** 由当前 UI 主题色与明暗模式派生 NekoMeow 吉祥物与字标所需的 CSS 变量值。 */
export function deriveNekoPalette(color: string, isDarkMode: boolean): NekoPalette {
  const baseHex = resolveThemeColorHex(color);
  const primary = ensureNekoTileColor(baseHex);
  const edge = mixColor(primary, "#0b1020", 0.34);
  const soft = mixColor(primary, WHITE, 0.72);
  const surface = isDarkMode ? "#141720" : WHITE;
  const ink = isDarkMode ? "#F7F8FF" : "#20212B";
  const word = accentTextColor(baseHex, surface, 3.6);
  const star =
    contrastRatio(NEKO_DEFAULT_STAR, primary) >= 1.9 ? NEKO_DEFAULT_STAR : "#FFF5C2";
  return { primary, edge, soft, star, ink, word };
}
