import { examples } from "./examples.mjs";
const $ = (s) => document.querySelector(s);
const input = $("#input"),
  picker = $("#sample"),
  stage = $("#stage"),
  diag = $("#diagnostic");
const drafts = new Map();
let key,
  connection,
  debounce,
  timeout,
  notice,
  dark = false,
  lines = [];
for (const el of document.querySelectorAll("[data-i]")) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#nk-" + el.dataset.i);
  svg.append(use);
  svg.setAttribute("aria-hidden", "true");
  el.prepend(svg);
  if (el.title && !el.textContent.trim())
    el.setAttribute("aria-label", el.title);
}
for (const [id, { title }] of Object.entries(examples))
  picker.add(new Option(title, id));
function populate() {
  $("#lines").textContent = Array.from(
    { length: input.value.split("\n").length },
    (_, i) => i + 1,
  ).join("\n");
  $("#lines").scrollTop = input.scrollTop;
  $("#size").textContent = input.value.length + " 字符";
  $("#changed").textContent =
    examples[key].html === input.value ? "" : "· 已编辑";
}
input.onscroll = () => {
  $("#lines").scrollTop = input.scrollTop;
};
function status(kind, text) {
  $("#status").textContent = text;
  $("#status").dataset.kind = kind;
}
function log(text) {
  lines.push(text);
  lines = lines.slice(-60);
  $("#total").textContent = lines.length;
  $("#logs").textContent = lines.join("\n") || "暂无输出";
  $("#logs").scrollTop = $("#logs").scrollHeight;
}
function stop() {
  clearTimeout(debounce);
  clearTimeout(timeout);
  connection?.close();
  connection = null;
  stage.replaceChildren();
  $("#stop").disabled = true;
  status("idle", "已停止");
}
function fail(text) {
  stop();
  diag.className = "";
  diag.hidden = false;
  diag.textContent = text;
  log(text);
  status("error", "运行失败");
}
function run() {
  stop();
  diag.hidden = true;
  lines = [];
  $("#logs").textContent = "暂无输出";
  $("#total").textContent = "0";
  const source = input.value;
  if (source.length > 131072) return fail("作品超过 128 Ki 字符");
  const frame = document.createElement("iframe");
  frame.title = "隔离作品";
  frame.sandbox = "allow-scripts";
  frame.referrerPolicy = "no-referrer";
  const channel = new MessageChannel();
  connection = channel.port1;
  connection.onmessage = ({ data }) => {
    if (connection !== channel.port1 || typeof data?.text !== "string") return;
    const { kind, text } = data;
    if (kind === "ready") {
      clearTimeout(timeout);
      status(kind, "运行中 · " + text);
    } else if (kind === "error") fail(text);
    else if (kind === "warn") {
      diag.textContent = text;
      diag.hidden = false;
      diag.className = "warn";
      log(text);
    } else if (kind === "log") log(text);
  };
  frame.onload = () => {
    if (connection === channel.port1)
      frame.contentWindow.postMessage(
        { source, dark, mode: $("#mode").value },
        "*",
        [channel.port2],
      );
  };
  frame.src = "/frame";
  $("#stop").disabled = false;
  status("busy", "正在加载…");
  stage.append(frame);
  timeout = setTimeout(() => fail("预览初始化超时"), 6000);
}
function choose() {
  if (key) drafts.set(key, { html: input.value, mode: $("#mode").value });
  key = picker.value;
  const draft = drafts.get(key) || examples[key];
  input.value = draft.html;
  $("#mode").value = draft.mode || "kit";
  input.scrollTop = input.scrollLeft = 0;
  populate();
  run();
}
function flash(text) {
  clearTimeout(notice);
  $("#feedback").textContent = text;
  notice = setTimeout(() => ($("#feedback").textContent = ""), 1800);
}
function edited() {
  populate();
  clearTimeout(debounce);
  if ($("#auto").checked) debounce = setTimeout(run, 650);
}
input.oninput = edited;
input.onkeydown = (e) => {
  if (e.key === "Tab" && !e.shiftKey) {
    e.preventDefault();
    input.setRangeText("  ", input.selectionStart, input.selectionEnd, "end");
    edited();
  }
};
document.onkeydown = (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    e.preventDefault();
    run();
  }
  if (e.key === "Escape") $(".viewer").classList.remove("expanded");
};
$("#auto").onchange = () => {
  clearTimeout(debounce);
  if ($("#auto").checked) run();
};
$("#reset").onclick = () => {
  if (
    input.value !== examples[key].html &&
    !confirm("放弃这个示例的本次编辑并还原？")
  )
    return;
  drafts.delete(key);
  key = null;
  choose();
};
$("#copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText(input.value);
    flash("已复制源码");
  } catch {
    input.select();
    flash("请按 Ctrl+C 复制");
  }
};
$("#full").onclick = () => $(".viewer").classList.toggle("expanded");
$("#logButton").onclick = () => {
  $("#logs").hidden = !$("#logs").hidden;
  $("#logButton").ariaExpanded = String(!$("#logs").hidden);
};
$("#info").onclick = () => $("#guide").showModal();
$("#theme").onclick = () => {
  dark = !dark;
  $("#theme").ariaPressed = String(dark);
  run();
};
for (const btn of document.querySelectorAll("[data-w]"))
  btn.onclick = () => {
    stage.style.setProperty("--size", btn.dataset.w);
    for (const button of document.querySelectorAll("[data-w]"))
      button.ariaPressed = String(button === btn);
  };
$("#mode").onchange = run;
picker.onchange = choose;
$("#stop").onclick = stop;
$("#run").onclick = run;
choose();
