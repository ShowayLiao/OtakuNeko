// The runtime, model reference and playground share names and examples.
export const version = "1.0";
export const icons =
  "arrow-left arrow-right chevron-down chevron-up chevron-left chevron-right menu home plus minus check x pencil copy refresh-cw chart-column trending-up trending-down list-filter arrow-up-down search play pause film tv music image star heart bookmark eye circle-check calendar clock timer grid-2x2 list maximize minimize sun moon palette info triangle-alert circle-help sparkles library shuffle clapperboard trophy mouse-pointer-click shapes layers panels-top-left code-xml book-open monitor smartphone tablet panels-left-bottom".split(
    " ",
  );
export const charts = [
  "bar",
  "line",
  "pie",
  "donut",
  "horizontal",
  "sparkline",
  "ring",
];
export const modules = {
  layout: {
    title: "布局",
    classes:
      "page stack row grid grid-2 grid-3 split center between grow scroll section",
    usage:
      "stack 纵排，row 横排可换行，between 两端对齐，grow 填满余量，center 居中。grid 自适应，grid-2/3 限定最大列数，split 主次分栏。窄屏自动堆叠。scroll 局部滚动。",
    example:
      '<main class="page stack"><section class="grid-2"><div class="card">左栏</div><div class="card">右栏</div></section></main>',
  },
  type: {
    title: "排版与主题",
    classes:
      "title subtitle label caption muted accent value mono truncate compact relaxed hidden",
    tokens:
      "bg surface soft text muted border accent accent-soft on-accent success warning danger info gap pad radius-sm radius radius-lg shadow shadow-lg speed",
    usage:
      "原生标题、表单、表格、details、dialog 和 progress 已有基础样式。可在局部覆盖 CSS 变量，compact/relaxed 调整密度。自定义 CSS 放在基础层之后。",
    example:
      '<section class="compact" style="--accent:#b33d74"><h2 class="accent">樱花季</h2><p class="muted">四月特辑</p></section>',
  },
  controls: {
    title: "通用控件",
    classes:
      "card soft toolbar primary secondary ghost danger badge tag chip alert field group item empty skeleton avatar success warning info",
    usage:
      "用 button 搭配 primary/secondary/ghost/danger，disabled 原生禁用。chip 用 aria-pressed。alert/badge 搭配 success/warning/danger/info。field 包裹标签和控件。",
    example:
      '<label class="field">片名<input type="search"></label><button class="primary">查找</button>',
  },
  data: {
    title: "数据展示",
    classes: "stat delta table list ranking timeline steps legend kv",
    usage:
      "stat 包含标签和 value，delta 可配 success/danger。ranking、timeline、steps 用有序列表，kv 用 dl。表格放在 scroll 内。",
    example:
      '<article class="stat"><small>观看集数</small><b class="value">128</b><span class="delta success">↑ 12%</span></article>',
  },
  media: {
    title: "媒体",
    classes: "poster poster-grid media-card rating watch-progress",
    usage:
      "poster 为 2:3 封面，poster-grid 自动分列，media-card 组合标题、rating 和 progress。仅使用已提供的本地资源。",
    example:
      '<article class="media-card"><div class="poster center">海岸线</div><b>海岸线</b><span class="rating">★ 9.1</span><progress class="watch-progress" value="5" max="12"></progress></article>',
  },
  actions: {
    title: "交互",
    usage:
      "同一 data-tabs 内按顺序配对 data-tab 按钮与 data-panel 面板。data-open 按 ID 打开 dialog，内部按钮 data-close 关闭。button[data-toggle] 自动切换 aria-pressed。下拉用 details[data-menu]。短提示用 Neko.toast(文本)。",
    example:
      "<section data-tabs><button data-tab>春</button><button data-tab>夏</button><div data-panel>四月</div><div data-panel>七月</div></section>",
  },
  collection: {
    title: "搜索与分页",
    usage:
      "data-list 容器放 input[data-search]、select[data-filter] 或 button[data-filter=分类]、select[data-sort]。data-items 下每个直接子元素提供 data-category 和 data-字段。排序值为字段名，前置 - 表示降序。空值恢复全部。可选 data-size 每页数量，data-count、data-empty、data-pages 用作输出。替换数据后 Neko.table(容器)。",
    example:
      '<div data-list data-size="5"><input data-search aria-label="查找"><select data-sort aria-label="排序"><option value="-score">高分</option></select><div data-items><p data-score="8">夏日</p></div><div data-pages></div></div>',
  },
  chart: {
    title: "图表",
    usage:
      "Neko.chart(元素, 类型, 标签到数值的对象, 可选单位)。或在容器声明 data-chart、data-values 和可选 data-unit。pie/donut 非负。ring 使用首项百分数 0–100。原位置重复调用即可更新。",
    example:
      '<div data-chart="bar" data-values=\'{"春":12,"夏":8,"秋":10}\' data-unit="部"></div>',
  },
  icon: {
    title: "图标",
    usage:
      "data-icon 填图标名，或 Neko.icon(名称) 返回装饰用 SVG 元素。用 font-size 控制大小，继承文字色。图标按钮需加 aria-label。",
    example: '<button><i data-icon="star"></i> 收藏</button>',
  },
};
export function help(name) {
  const item = Object.hasOwn(modules, name) && modules[name];
  if (!item) throw new RangeError("Unknown UI Kit module");
  const names =
    name === "icon"
      ? icons.join(" ")
      : name === "chart"
        ? charts.join(" ")
        : item.classes;
  return [
    item.title,
    names,
    item.tokens
      ?.split(" ")
      .map((t) => "--" + t)
      .join(" "),
    item.usage,
    item.example,
  ]
    .filter(Boolean)
    .join("\n");
}
export const summary = [
  "Neko UI " +
    version +
    " · 使用标准 HTML 片段。标题、button、表单、table、details、progress 已有样式。默认响应式、明暗适配。可自由写 CSS 和原生 JS，无需重复基础样式。",
  ...["layout", "controls", "data", "media"].map(
    (key) => key + " · " + modules[key].classes,
  ),
  "文字 muted accent value caption。变量 --bg --surface --text --muted --accent --border --radius --gap。",
  "按需查 " +
    Object.keys(modules).join("/") +
    "。交互用 data-*。Neko.chart(el,'bar',{春:12,夏:8})，Neko.toast('完成')。",
].join("\n");
