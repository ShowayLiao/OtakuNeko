import { charts } from "./manifest.mjs";

const palette = [
  "var(--accent)",
  "#33c4ab",
  "#ffb657",
  "#a08afb",
  "#f68198",
  "#58c8f4",
];
function svg(tag, attrs = {}, text) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs))
    el.setAttribute(key, String(value));
  if (text !== undefined) el.textContent = text;
  return el;
}
const label = (x, y, text, anchor = "middle") =>
  svg(
    "text",
    { x, y, fill: "var(--muted)", "font-size": 12, "text-anchor": anchor },
    text,
  );
function title(shape, text) {
  shape.setAttribute("tabindex", "0");
  shape.setAttribute("aria-label", text);
  shape.append(svg("title", {}, text));
  return shape;
}

export function chart(host, kind, values, unit = "") {
  const data = Object.entries(values ?? {});
  const nums = data.map(([, n]) => n);
  const circular = ["pie", "donut", "ring"].includes(kind);
  const total = nums.reduce((a, b) => a + b, 0);
  if (
    !charts.includes(kind) ||
    !data.length ||
    nums.some((n) => !Number.isFinite(n)) ||
    !Number.isFinite(total) ||
    (circular &&
      (Math.min(...nums) < 0 || (kind === "ring" ? nums[0] > 100 : !total)))
  ) {
    host.textContent = "暂无可显示的数据";
    return;
  }
  const hint = (i) => data[i][0] + " · " + nums[i] + unit;
  const plot = svg("svg", {
    "data-plot": kind,
    role: "img",
    "aria-label": data.map((_, i) => hint(i)).join("，"),
    width: "100%",
  });
  host.replaceChildren(plot);
  plot.style.display = "block";
  if (circular) {
    const ring = kind === "ring";
    plot.setAttribute("viewBox", "0 0 300 172");
    const x = ring ? 150 : 86;
    const r = kind === "pie" ? 35 : 58;
    const arc = (offset, percent, color) =>
      svg("circle", {
        cx: x,
        cy: 86,
        r,
        fill: "none",
        stroke: color,
        "stroke-width": kind === "pie" ? 70 : 20,
        pathLength: 100,
        "stroke-dasharray": percent + " " + (100 - percent),
        "stroke-dashoffset": -offset,
        transform: "rotate(-90 " + x + " 86)",
      });
    plot.append(arc(0, 100, "var(--soft)"));
    let offset = 0;
    const slices = ring ? data.slice(0, 1) : data;
    const step = Math.min(30, 160 / slices.length);
    slices.forEach(([name, n], i) => {
      const color = palette[i % palette.length];
      const ratio = ring ? n : (n / total) * 100;
      if (ratio > 0) plot.append(title(arc(offset, ratio, color), hint(i)));
      offset += ratio;
      if (!ring) {
        const y = 86 + (i - (data.length - 1) / 2) * step;
        plot.append(
          svg("circle", { cx: 181, cy: y, r: 4, fill: color }),
          label(193, y + 4, name.slice(0, 7), "start"),
          label(294, y + 4, Math.round(ratio) + "%", "end"),
        );
      }
    });
    if (kind !== "pie") {
      plot.append(
        svg(
          "text",
          {
            x,
            y: 88,
            "text-anchor": "middle",
            "font-size": 24,
            "font-weight": 650,
            fill: "var(--text)",
          },
          ring ? nums[0] + "%" : +total.toFixed(2),
        ),
        label(
          x,
          108,
          ring ? data[0][0] : unit === "%" ? "类型占比" : "合计" + unit,
        ),
      );
    }
    return;
  }
  const high = Math.max(0, ...nums),
    low = Math.min(0, ...nums);
  const range = high - low || 1;
  if (kind === "horizontal") {
    plot.setAttribute("viewBox", "0 0 460 " + 30 * data.length);
    const zero = 115 - (low / range) * 278;
    data.forEach(([name, n], i) => {
      const y = i * 30;
      const width = (n / range) * 278;
      plot.append(
        label(0, y + 18, name.slice(0, 12), "start"),
        title(
          svg("rect", {
            x: Math.min(zero, zero + width),
            y: y + 6,
            width: Math.abs(width),
            height: 16,
            rx: 4,
            fill: "var(--accent)",
          }),
          hint(i),
        ),
        label(458, y + 18, n + unit, "end"),
      );
    });
    return;
  }
  const mini = kind === "sparkline",
    bar = kind === "bar";
  const top = mini ? 5 : 14,
    bottom = mini ? 57 : 176,
    left = mini ? 5 : 36;
  plot.setAttribute("viewBox", "0 0 520 " + (mini ? 62 : 206));
  const max = high || (!low ? 1 : 0);
  const y = (n) => top + ((max - n) / range) * (bottom - top);
  const spacing = (508 - left) / Math.max(1, data.length - (bar ? 0 : 1));
  const x = (i) => left + spacing * (i + (bar ? 0.5 : 0));
  const steps = Number.isInteger(range) && range % 5 === 0 ? 5 : 4;
  if (!mini)
    for (let i = 0; i <= steps; i++) {
      const n = max - (i * range) / steps;
      plot.append(
        svg("line", {
          x1: left,
          x2: 512,
          y1: y(n),
          y2: y(n),
          stroke: "var(--border)",
          "stroke-dasharray": "3 4",
        }),
        label(left - 8, y(n) + 4, +n.toFixed(2), "end"),
      );
    }
  if (!bar) {
    const points = nums.map((n, i) => x(i) + "," + y(n)).join(" ");
    plot.append(
      svg("polygon", {
        points:
          x(0) +
          "," +
          bottom +
          " " +
          points +
          " " +
          x(nums.length - 1) +
          "," +
          bottom,
        fill: "var(--accent)",
        opacity: 0.085,
      }),
      svg("polyline", {
        points,
        stroke: "var(--accent)",
        "stroke-linejoin": "round",
        "stroke-width": 3,
        fill: "none",
      }),
    );
  }
  const width = Math.min(spacing * 0.54, 44);
  data.forEach(([name, n], i) => {
    if (!mini && i % Math.ceil(data.length / 12) === 0) {
      const tick = label(
        x(i),
        198,
        name.slice(0, 5),
        !bar && i === data.length - 1 ? "end" : "middle",
      );
      if (i % 2 === 1 && data.length > 7) tick.classList.add("minor-tick");
      plot.append(tick);
    }
    const shape = bar
      ? svg("rect", {
          x: x(i) - width / 2,
          y: Math.min(y(0), y(n)),
          width,
          height: Math.abs(y(0) - y(n)),
          rx: 4,
          fill: "var(--accent)",
        })
      : svg("circle", {
          cx: x(i),
          cy: y(n),
          r: mini ? 2 : 4,
          stroke: "var(--accent)",
          "stroke-width": 2,
          fill: "var(--surface)",
        });
    plot.append(title(shape, hint(i)));
  });
}
