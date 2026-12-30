import { charts, icons, modules, summary, help } from "./manifest.mjs";
const works = [
  ["海风来信", "日常", 9.2, 11],
  ["星轨列车", "科幻", 8.7, 6],
  ["晴空以南", "日常", 8.1, 3],
  ["夜航灯塔", "奇幻", 9.4, 12],
  ["青柠假期", "日常", 7.9, 9],
  ["逆光旅人", "奇幻", 8.9, 4],
  ["八月纪行", "日常", 8.6, 7],
  ["昨日回声", "科幻", 9.1, 1],
  ["山海一刻", "奇幻", 9.3, 4],
  ["远日点", "科幻", 8.2, 2],
  ["飞鸟电台", "日常", 8.4, 8],
  ["云层之上", "奇幻", 8.8, 10],
];
const i = (name) => '<i data-icon="' + name + '"></i>';
const chart = (kind, data, unit = "") =>
  `<div data-chart="${kind}" data-values='${JSON.stringify(data)}' data-unit="${unit}"></div>`;
const series = {
  "1月": 18,
  "2月": 27,
  "3月": 20,
  "4月": 32,
  "5月": 24,
  "6月": 35,
  "7月": 44,
  "8月": 37,
  "9月": 28,
  "10月": 40,
  "11月": 30,
  "12月": 45,
};
const genres = { 日常: 38, 奇幻: 27, 科幻: 21, 其他: 14 };
const tags = ["全部", "日常", "奇幻", "科幻"]
  .map(
    (name, n) =>
      `<button class="chip" data-filter="${n ? name : ""}">${name}</button>`,
  )
  .join("");
const controls = `<div class="toolbar"><div class="group">${tags}</div><div class="row"><input data-search type="search" placeholder="搜索片名…" aria-label="搜索片名"><select data-sort aria-label="排序"><option value="">默认顺序</option><option value="-score">评分从高到低</option><option value="score">评分从低到高</option><option value="-progress">进度优先</option></select></div></div>`;
function poster(name, n) {
  return `<div class="poster print" style="--hue:${n * 43}deg;--pos:${((n * 47) % 58) + 42}%"><strong>${name}</strong><small>NEKO ／ ${String(n + 1).padStart(2, "0")}</small></div>`;
}
function gallery(library) {
  return `<section class="stack" data-list data-size="8">${controls}<small>共 <b data-count></b> 部作品</small>
 <div class="poster-grid" data-items>${works
   .map(
     ([name, type, score, progress], n) => `
 <article class="media-card" data-category="${type}" data-score="${score}" data-progress="${progress}">
 ${poster(name, n)}
 <div class="between"><b>${name}</b><span class="rating">★ ${score}</span></div>
 <small>${type} · 已看 ${progress} / 12</small><progress class="watch-progress" value="${progress}" max="12"></progress>
 ${
   library
     ? `<button data-open="detail-${n}">作品详情</button>
 <dialog id="detail-${n}"><div class="stack"><h2>${name}</h2>${poster(name, n)}<span>${type} · 评分 ${score} · 共 12 集</span><button data-close>返回收藏馆</button></div></dialog>`
     : `<button data-toggle>${i("heart")} 想看</button>`
 }
 </article>`,
   )
   .join(
     "",
   )}</div><p class="empty" data-empty>没有符合条件的作品</p><div data-pages></div></section>`;
}
const stats = [
  ["tv", "追番总数", 32, "部"],
  ["clapperboard", "观看集数", 380, "集"],
  ["clock", "观看时长", 152, "小时"],
  ["star", "平均评分", "8.7", "分"],
];
const report = `<div class="stack report">
 <div class="hero">
 <div class="eyebrow">2026 &nbsp; / &nbsp; ANIME RECAP</div>
 <h2>我的追番年报</h2>
 <p>这一年，在 32 个故事里遇见不同的世界。</p>
 </div>
 <div class="metrics">${stats
   .map(
     ([glyph, name, n, unit]) => `
 <article class="stat">
 ${i(glyph)}<div><div class="muted">${name}</div><strong class="value">${n} <small>${unit}</small></strong></div>
 </article>`,
   )
   .join("")}</div>
 <div class="split">
 <article class="card stack">
 <div class="between"><h3>每月观看集数</h3><div class="group compact"><button data-view="bar" aria-label="柱状图" aria-pressed="true">${i("chart-column")}</button><button data-view="line" aria-label="折线图" aria-pressed="false">${i("trending-up")}</button></div></div>
 ${chart("bar", series, "集")}</article>
 <article class="card stack"><h3>偏好类型</h3>${chart("donut", genres, "%")}</article>
 </div>
 <section class="card stack"><h3>年度高分作品</h3>
 ${[...works]
   .sort((a, b) => b[2] - a[2])
   .slice(0, 3)
   .map(
     ([name, type, score], n) =>
       `<div class="row"><b class="accent">0${n + 1}</b><b>${name}</b><small class="grow">${type}</small><span class="rating">★ ${score}</span></div>`,
   )
   .join("")}
 </section></div>`;
function changeChart(root, Neko) {
  const plot = root.querySelector("[data-chart]");
  const buttons = root.querySelectorAll("[data-view]");
  for (const btn of buttons)
    btn.onclick = () => {
      for (const other of buttons)
        other.setAttribute("aria-pressed", String(other === btn));
      Neko.chart(plot, btn.dataset.view, JSON.parse(plot.dataset.values), "集");
    };
}
const progress = `<div class="stack" data-list data-size="6">${controls}<div class="scroll"><table><thead><tr><th>作品</th><th>类型</th><th>评分</th><th>进度</th><th>更新</th></tr></thead><tbody data-items>
 ${works.map(([name, type, score, n]) => `<tr data-score="${score}" data-category="${type}" data-progress="${n}"><td>${name}</td><td>${type}</td><td>${score}</td><td><progress value="${n}" max="12"></progress> <small>${n}/12</small></td><td><button data-plus ${n === 12 ? "disabled" : ""}>+1</button></td></tr>`).join("")}
 </tbody></table></div><p data-empty>未找到作品</p><div data-pages></div></div>`;
function advance(root, Neko) {
  for (const button of root.querySelectorAll("[data-plus]"))
    button.onclick = () => {
      const row = button.closest("tr");
      const n = Number(row.dataset.progress) + 1;
      row.dataset.progress = String(n);
      row.querySelector("progress").value = n;
      row.querySelector("small").textContent = n + "/12";
      button.disabled = n === 12;
      const sort = root.querySelector("[data-sort]");
      if (sort.value === "-progress")
        sort.dispatchEvent(new Event("input", { bubbles: true }));
      Neko.toast(n === 12 ? "已看完" : "已更新至第 " + n + " 集");
    };
}
function choose(root) {
  const slides = Array.from(root.querySelectorAll("[data-pick]"));
  let current = 0;
  root.querySelector("button").onclick = () => {
    slides[current].hidden = true;
    current =
      (current + 1 + Math.floor(Math.random() * (slides.length - 1))) %
      slides.length;
    slides[current].hidden = false;
  };
}
function sky(root) {
  const canvas = root.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  let hue = 202;
  function paint() {
    ctx.fillStyle = "#0c1631";
    ctx.fillRect(0, 0, 900, 460);
    for (let n = 0; n < 250; n++) {
      ctx.fillStyle = "white";
      ctx.globalAlpha = Math.random();
      ctx.fillRect(Math.random() * 900, Math.random() * 460, 2, 2);
    }
    ctx.globalAlpha = 1;
    for (let j = 0; j < 90; j++) {
      ctx.beginPath();
      for (let x = 0; x <= 900; x += 3) {
        const y =
          230 +
          Math.cos((x + j * 1.9) / 104) * 82 +
          Math.sin((x - j) / 53) * 25 +
          j * 1.75;
        ctx.lineTo(x, y);
      }
      ctx.strokeStyle = "hsla(" + (hue + j) + ",90%,74%,0.55)";
      ctx.stroke();
    }
  }
  root.querySelector("button").onclick = () => {
    hue = (hue + 53) % 360;
    paint();
  };
  paint();
}
const components = `<div class="stack">
<section class="card stack"><h3>按钮与状态</h3>
<div class="row"><button class="primary">主按钮</button><button class="secondary">次按钮</button><button class="ghost">幽灵按钮</button><button class="danger">危险操作</button><button disabled>禁用</button></div>
<div class="row"><span class="badge info">播放中</span><span class="badge success">已完成</span><span class="badge warning">将到期</span><span class="badge danger">未通过</span><span class="tag">日常</span><button class="chip" data-toggle>选择标签</button></div></section>
<section class="card stack"><h3>表单与反馈</h3>
<div class="grid-2"><label class="field">片名<input placeholder="输入片名"></label><label class="field">分类<select><option>日常</option><option>科幻</option></select></label></div>
<label class="field">短评<textarea placeholder="写下你的感想"></textarea></label>
<div class="row"><label><input type="checkbox" checked> 已观看</label><label><input type="radio" name="a" checked> 公开</label><label><input type="radio" name="a"> 私密</label><input aria-label="音量" type="range"></div>
<div class="alert info">表单只在当前示例中生效。</div></section>
<div class="grid-2"><div class="card"><div class="item"><span class="avatar">夏</span> 夏日列车</div><div class="item"><span class="avatar">秋</span> 秋日纪行</div></div><div class="card stack"><div class="skeleton"></div><div class="skeleton"></div><div class="caption">加载占位</div></div></div>
<div class="empty soft">暂无收藏</div></div>`;
const interactions = `<div class="stack"><section class="card stack" data-tabs>
<h3>标签页</h3><div class="group"><button data-tab>在看</button><button data-tab>看过</button><button data-tab>想看</button></div>
<div data-panel>海风来信 · 11/12</div><div data-panel>夜航灯塔 · 12/12</div><div data-panel>等待新的旅程</div></section>
<div class="card stack"><h3>弹窗、菜单和开关</h3><div class="row">
<button class="primary" data-open="pop">打开弹窗</button><button id="toast">显示提示</button>
<button data-toggle>${i("heart")} 收藏</button>
<details data-menu><summary>更多操作</summary><div class="card stack"><button data-open="pop">查看详情</button><button>收起菜单</button></div></details></div>
<details><summary>折叠面板</summary>使用浏览器原生折叠行为。</details>
<dialog id="pop"><div class="stack"><h3>海风来信</h3><p>故事即将迎来结局，还剩最后一集。</p><button data-close class="primary">知道了</button></div></dialog></div></div>`;
function notices(root, Neko) {
  for (const btn of root.querySelectorAll(
    "#toast,.card button:not([data-toggle])",
  ))
    btn.onclick = () =>
      Neko.toast(
        btn.id === "toast" ? "已加入收藏" : btn.textContent + " · 已点击",
      );
}
function copyNames(root, Neko) {
  for (const btn of root.querySelectorAll("[data-name]"))
    btn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(btn.dataset.name);
        Neko.toast("已复制 " + btn.dataset.name);
      } catch {
        Neko.toast(btn.dataset.name);
      }
    };
}
const blocks = (...names) =>
  names
    .map(
      (key) =>
        '<div class="card stack"><h3>' +
        modules[key].title +
        "</h3>" +
        modules[key].example +
        "</div>",
    )
    .join("");
export const groups = ["作品示例", "组件库", "开发参考"];
export const samples = {
  report: [0, "年度追番报告", "chart-column", report, changeChart],
  browse: [0, "新番筛选器", "list-filter", gallery(false)],
  progress: [0, "观看进度看板", "circle-check", progress, advance],
  random: [
    0,
    "随机番剧抽选器",
    "shuffle",
    `<div class="center"><section class="card stack" style="width:min(285px,80cqi)"><h2>今晚看什么？</h2>${works.map(([name], n) => `<div data-pick ${n ? "hidden" : ""}>${poster(name, n)}</div>`).join("")}<button class="primary" data-random>${i("shuffle")} 抽一部</button></section></div>`,
    choose,
  ],
  library: [0, "动画收藏馆", "library", gallery(true)],
  custom: [
    0,
    "星海画布",
    "sparkles",
    '<section class="space-art"><h2>星海潮汐</h2><canvas width="900" height="460"></canvas><button>变换光谱</button></section>',
    sky,
  ],
  style: [
    1,
    "基础样式",
    "palette",
    `<div class="stack"><section class="card stack"><h3>色彩</h3><div class="swatches">${modules.type.tokens
      .split(" ")
      .slice(0, 13)
      .map((t) => `<div><div style="background:var(--${t})"></div>--${t}</div>`)
      .join(
        "",
      )}</div></section><div class="card stack"><h1>一级标题</h1><h2>二级标题</h2><h3>三级标题</h3><p>在夏日海岸，等一班开往远方的列车。</p><blockquote>像风一样，去看看这个世界。</blockquote><code>--accent</code></div>${blocks("type")}</div>`,
  ],
  layout: [
    1,
    "布局与排版",
    "panels-top-left",
    '<div class="stack">' +
      ["grid", "grid-2", "grid-3", "split", "row", "stack", "between", "center"]
        .map(
          (k) =>
            `<section class="card stack"><b>${k}</b><div class="${k}">${[
              1, 2, 3, 4,
            ]
              .slice(0, k === "split" ? 2 : k === "grid-3" ? 3 : 4)
              .map((n) => '<div class="alert info center">' + n + "</div>")
              .join("")}</div></section>`,
        )
        .join("") +
      "</div>",
  ],
  controls: [1, "通用组件", "shapes", components, notices],
  interactions: [
    1,
    "交互控件",
    "mouse-pointer-click",
    interactions,
    function (root, Neko) {
      root.querySelector("#toast").onclick = () => Neko.toast("已加入收藏");
    },
  ],
  charts: [
    1,
    "数据与图表",
    "trending-up",
    `<div class="grid-2">${charts.map((k, n) => `<article class="card stack"><h3>${["柱状图", "折线图", "饼图", "环形图", "横向条形图", "迷你趋势图", "环形进度"][n]} · ${k}</h3>${chart(k, k === "ring" ? { 完成度: 72 } : genres, "%")}</article>`).join("")}${blocks("data")}<div class="card stack"><ol class="ranking"><li>星轨列车</li><li>青柠假期</li></ol><ul class="timeline"><li>第一话</li><li>第二话</li></ul><ol class="steps"><li>选择</li><li>确认</li></ol><dl class="kv"><dt>更新日</dt><dd>周五</dd></dl></div></div>`,
  ],
  icons: [
    1,
    "媒体与图标",
    "image",
    `<div class="stack"><div class="poster-grid">${works
      .slice(0, 4)
      .map(([name], n) => poster(name, n))
      .join(
        "",
      )}</div><h3>Lucide · ${icons.length} 枚图标，点击复制名称</h3><div class="icons">${icons.map((name) => `<button data-name="${name}">${i(name)}<small>${name}</small></button>`).join("")}</div></div>`,
    copyNames,
  ],
  ai: [2, "AI 能力清单", "book-open", "", null],
};
export const reference = [summary, ...Object.keys(modules).map(help)].join(
  "\n\n",
);
