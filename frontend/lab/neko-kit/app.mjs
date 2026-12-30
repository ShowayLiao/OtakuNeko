import { samples, groups, reference } from "./samples.mjs";
import { mount, icon } from "./runtime.mjs";
import { modules, help, summary } from "./manifest.mjs";
const $ = (selector) => document.querySelector(selector);
const root = $("#work");
const source = $("#source");
const frame = $(".frame");
let kit, current, feedback;
function message(text) {
  $("#feedback").textContent = text;
  clearTimeout(feedback);
  feedback = setTimeout(() => ($("#feedback").textContent = ""), 1900);
}
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    message("已复制到剪贴板");
  } catch {
    message("无法访问剪贴板，请在源码中手动复制");
  }
}
for (const el of document.querySelectorAll("[data-symbol]")) {
  el.prepend(icon(el.dataset.symbol));
  if (el.ariaLabel) el.title = el.ariaLabel;
}
groups.forEach((title, n) => {
  const label = document.createElement("h2");
  label.textContent = title;
  $("nav").append(label);
  for (const [key, [group, name, glyph]] of Object.entries(samples)) {
    if (n !== group) continue;
    const item = document.createElement("a");
    item.href = "#" + key;
    item.append(icon(glyph), name);
    $("nav").append(item);
  }
});
function renderDocs() {
  const list = document.createElement("div");
  list.className = "stack";
  for (const [key, name, text] of [
    ["summary", "核心速查", summary],
    ...Object.keys(modules).map((k) => [k, modules[k].title, help(k)]),
  ]) {
    const section = document.createElement("section");
    section.className = "card stack";
    const header = document.createElement("div");
    header.className = "between";
    const button = document.createElement("button");
    button.textContent = "复制" + (key === "summary" ? "核心速查" : "说明");
    button.onclick = () => copy(text);
    const pre = document.createElement("pre");
    pre.textContent = text;
    header.append(name + " · " + key, button);
    section.append(header, pre);
    list.append(section);
  }
  root.append(list);
}
function mode(code) {
  root.hidden = code;
  source.hidden = !code;
  $("#preview").ariaPressed = String(!code);
  $("#code").ariaPressed = String(code);
}
function render() {
  const hash = location.hash.slice(1);
  current = Object.hasOwn(samples, hash) ? hash : "report";
  const [group, name, , html, run] = samples[current];
  kit?.destroy();
  clearTimeout(feedback);
  $("#feedback").textContent = "";
  document.body.classList.remove("opened");
  $("#section").textContent = groups[group];
  $(".heading h1").textContent = name;
  $("#tag").textContent =
    current === "ai"
      ? "Manifest"
      : run || html.includes("data-")
        ? "HTML + JS"
        : "HTML";
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === "#" + current) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  // Only local, authored fixtures. Never render user/model input in this lab.
  root.innerHTML = html;
  if (current === "ai") renderDocs();
  kit = mount(root);
  run?.(root, kit);
  source.textContent =
    current === "ai"
      ? reference
      : html +
        (run
          ? "\n\n// 组件初始化后调用\n(" + run.toString() + ")(root, Neko)"
          : "");
  mode(false);
  $(".stage").scrollTop = 0;
  window.scrollTo(0, 0);
}
window.onhashchange = render;
$("#menu").onclick = () => document.body.classList.toggle("opened");
$("#veil").onclick = $("nav").onclick = () =>
  document.body.classList.remove("opened");
$("#theme").onclick = () => {
  const dark = document.documentElement.dataset.appearance !== "dark";
  document.documentElement.dataset.appearance = dark ? "dark" : "light";
  $("#theme").replaceChildren(icon(dark ? "sun" : "moon"));
};
$(".tint input").oninput = (event) => {
  const color = event.target.value;
  document.documentElement.style.setProperty("--ink", color);
  root.style.setProperty("--accent", color);
};
$("#preview").onclick = () => mode(false);
$("#code").onclick = () => mode(true);
$("#copy").onclick = () => copy(source.textContent);
$("#reset").onclick = () => {
  render();
  message("已恢复初始状态");
};
for (const btn of document.querySelectorAll("[data-width]"))
  btn.onclick = () => {
    for (const other of document.querySelectorAll("[data-width]"))
      other.ariaPressed = String(other === btn);
    $(".stage").style.setProperty("--width", btn.dataset.width || "100%");
    $("#work").classList.toggle("narrow", !!btn.dataset.width);
  };
$("#expand").onclick = () => {
  const full = frame.classList.toggle("expanded");
  $("#expand").replaceChildren(icon(full ? "minimize" : "maximize"));
  $("#expand").title = $("#expand").ariaLabel = full ? "退出展开" : "展开预览";
};
document.addEventListener("keydown", (event) => {
  if (
    event.key !== "Escape" ||
    document.querySelector("dialog[open],details[data-menu][open]")
  )
    return;
  document.body.classList.remove("opened");
  if (frame.classList.contains("expanded")) $("#expand").click();
});
render();
