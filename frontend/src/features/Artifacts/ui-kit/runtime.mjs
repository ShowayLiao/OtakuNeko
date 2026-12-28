import { chart } from "./chart.mjs";
import { icons } from "./manifest.mjs";

const all = (root, selector) => Array.from(root.querySelectorAll(selector));
function owned(root, scope, selector) {
  return all(root, selector).filter((el) => el.closest(scope) === root);
}
export function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const el = document.createElementNS(ns, "svg");
  el.setAttribute("width", "1em");
  el.setAttribute("height", "1em");
  el.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute(
    "href",
    "#nk-" + (icons.includes(name) ? name : "circle-help"),
  );
  el.append(use);
  return el;
}
const collator = new Intl.Collator("zh-CN", {
  numeric: true,
  sensitivity: "base",
});
const collections = new WeakMap();
export function table(root, reserve = () => {}, signal) {
  const members = (selector) => owned(root, "[data-list]", selector);
  const container = members("[data-items]")[0];
  if (!container) return;
  const items = Array.from(container.children);
  const pageSize = Math.max(
    1,
    Math.floor(Number(root.dataset.size) || items.length || 1),
  );
  const outlets = members("[data-pages]").slice(0, 2);
  const maxPages = Math.ceil(items.length / pageSize);
  if (maxPages > 1) reserve(outlets.length * Math.min(7, maxPages));
  let page = 1;
  const filters = members("button[data-filter]");
  let filter =
    filters.find((btn) => btn.getAttribute("aria-pressed") === "true")?.dataset
      .filter ?? "";
  function draw() {
    const q = members("[data-search]")[0]?.value.trim().toLowerCase() || "";
    const category = members("select[data-filter]")[0]?.value ?? filter;
    const order = members("[data-sort]")[0]?.value || "";
    const key = order.replace(/^-/, "");
    filters.forEach((btn) =>
      btn.setAttribute("aria-pressed", String(btn.dataset.filter === category)),
    );
    const rows = items.filter(
      (item) =>
        (!category || item.dataset.category === category) &&
        item.textContent.toLowerCase().includes(q),
    );
    if (key)
      rows.sort((a, b) => {
        const x = a.dataset[key] ?? "",
          y = b.dataset[key] ?? "";
        const delta =
          x && y && Number.isFinite(+x) && Number.isFinite(+y)
            ? Number(x) - Number(y)
            : collator.compare(x, y);
        return order.startsWith("-") ? -delta : delta;
      });
    const pages = Math.ceil(rows.length / pageSize);
    page = Math.min(page, pages || 1);
    const visible = rows.slice((page - 1) * pageSize, page * pageSize);
    for (const item of items) item.hidden = true;
    for (const item of visible) item.hidden = false;
    container.prepend(...visible);
    for (const count of members("[data-count]"))
      count.textContent = String(rows.length);
    for (const empty of members("[data-empty]")) empty.hidden = rows.length > 0;
    for (const nav of outlets) {
      nav.replaceChildren();
      if (pages < 2) continue;
      const start = Math.max(1, Math.min(page - 3, pages - 6));
      for (let i = start; i <= Math.min(pages, start + 6); i++) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = String(i);
        btn.setAttribute("aria-label", "第 " + i + " 页");
        if (page === i) btn.setAttribute("aria-current", "page");
        btn.onclick = () => {
          if (signal?.aborted) return;
          page = i;
          draw();
          nav.querySelector('[aria-current="page"]')?.focus();
        };
        nav.append(btn);
      }
    }
  }
  collections.set(root, (button) => {
    if (button) filter = button.dataset.filter;
    page = 1;
    draw();
  });
  draw();
}

function selectTab(root, index) {
  const tabs = owned(root, "[data-tabs]", "[data-tab]");
  const panels = owned(root, "[data-tabs]", "[data-panel]");
  tabs.forEach((tab, i) => {
    // Use ordinary pressed buttons so markup needs no tablist/panel IDs.
    tab.setAttribute("aria-pressed", String(i === index));
    tab.tabIndex = i === index ? 0 : -1;
  });
  panels.forEach((panel, i) => (panel.hidden = i !== index));
}

export function mount(root, reserve = () => {}) {
  const controller = new AbortController();
  const on = (target, event, fn) =>
    target.addEventListener(event, fn, { signal: controller.signal });
  let toastNode, timer;
  function toast(text) {
    toastNode?.remove();
    clearTimeout(timer);
    toastNode = document.createElement("div");
    toastNode.className = "neko-toast";
    toastNode.setAttribute("role", "status");
    toastNode.textContent = text;
    root.append(toastNode);
    timer = setTimeout(() => toastNode.remove(), 2300);
  }
  for (const el of all(root, "[data-icon]"))
    el.replaceChildren(icon(el.dataset.icon));
  for (const el of all(root, "[data-chart]")) {
    let values;
    try {
      values = JSON.parse(el.dataset.values);
    } catch {
      values = null;
    }
    chart(el, el.dataset.chart, values, el.dataset.unit);
  }
  const bindTable = (el) => table(el, reserve, controller.signal);
  for (const el of all(root, "[data-list]")) bindTable(el);
  for (const el of all(root, "[data-tabs]")) {
    const tabs = owned(el, "[data-tabs]", "[data-tab]");
    selectTab(
      el,
      Math.max(
        0,
        tabs.findIndex((tab) => tab.getAttribute("aria-pressed") === "true"),
      ),
    );
  }
  for (const el of all(root, "[data-toggle]"))
    if (!el.hasAttribute("aria-pressed"))
      el.setAttribute("aria-pressed", "false");
  function closeMenus(event) {
    for (const menu of all(root, "details[data-menu][open]")) {
      if (
        event.key === "Escape" ||
        !menu.contains(event.target) ||
        event.target.closest("button")
      ) {
        menu.open = false;
        if (event.key === "Escape") menu.querySelector("summary")?.focus();
      }
    }
  }
  on(root.ownerDocument, "click", closeMenus);
  on(root, "keydown", (event) => {
    if (event.key === "Escape") closeMenus(event);
    const tab = event.target.closest("[data-tab]");
    if (!tab) return;
    const group = tab.closest("[data-tabs]");
    if (!group) return;
    const tabs = owned(group, "[data-tabs]", "[data-tab]");
    const index = tabs.indexOf(tab);
    const next = {
      ArrowRight: index + 1,
      ArrowLeft: index - 1,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      const n = (next + tabs.length) % tabs.length;
      selectTab(group, n);
      tabs[n].focus();
    }
  });
  on(root, "input", (event) => {
    if (event.target.matches("[data-search],select[data-filter],[data-sort]"))
      collections.get(event.target.closest("[data-list]"))?.();
  });
  on(root, "click", (event) => {
    const btn = event.target.closest("button");
    if (!btn) return;
    if (btn.hasAttribute("data-toggle"))
      btn.setAttribute(
        "aria-pressed",
        String(btn.getAttribute("aria-pressed") !== "true"),
      );
    if (btn.hasAttribute("data-filter"))
      collections.get(btn.closest("[data-list]"))?.(btn);
    if (btn.hasAttribute("data-close")) btn.closest("dialog")?.close();
    if (btn.dataset.open)
      all(root, "dialog")
        .find((d) => d.id === btn.dataset.open)
        ?.showModal();
    const group = btn.closest("[data-tabs]");
    if (group && btn.hasAttribute("data-tab"))
      selectTab(group, owned(group, "[data-tabs]", "[data-tab]").indexOf(btn));
  });
  return {
    chart,
    table: bindTable,
    icon,
    toast,
    destroy() {
      controller.abort();
      clearTimeout(timer);
      toastNode?.remove();
      for (const dialog of all(root, "dialog[open]")) dialog.close();
    },
  };
}
