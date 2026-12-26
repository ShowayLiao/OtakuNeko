import samples from "../../.tmp/protocol.json";
import { readHtmlArtifact } from "../../src/services/agent/htmlArtifact.ts";

const $ = (id) => document.getElementById(id);
const view = $("view");
let tab = 0,
  current = 0,
  port,
  timer;
function showText(text) {
  const pre = document.createElement("pre");
  pre.textContent = text;
  view.replaceChildren(pre);
}
function mark(group, index) {
  [...$(group).children].forEach((button, i) =>
    button.setAttribute("aria-pressed", String(i === index)),
  );
}
function show() {
  port?.close();
  clearTimeout(timer);
  port = null;
  view.replaceChildren();
  view.scrollTop = 0;
  mark("cases", current);
  mark("tabs", tab);
  const example = samples[current];
  const { row, run, rich, topics, instruction, history } = example;
  const meta = row.html_artifact;
  const artifact = readHtmlArtifact(row, run);
  const invalid = meta.status !== "none" && !artifact;
  $("question").textContent = example.question;
  $("type").textContent = artifact
    ? "HTML 作品　/　" + (artifact.mode === "free" ? "自由样式" : "Neko UI 1.0")
    : invalid
      ? "格式无效"
      : "普通回答　/　" + (rich ? "GenUI v2" : "Markdown");
  $("info").textContent =
    "Kit 摘要" +
    (topics.length ? " + " + topics.join("、") : "") +
    "　·　完整扩展指令 " +
    instruction.length.toLocaleString() +
    " 字符";
  $("reload").hidden = tab !== 0 || !artifact;
  $("state").textContent = [
    "未创建隔离窗口",
    "模型的预设回答，按纯文本展示",
    "本轮实际注入的扩展指令，包含 GenUI v2 规则",
    "下一轮的消息内容",
    "仅展示格式协商和作品字段",
  ][tab];
  if (tab) {
    showText(
      [
        null,
        row.content,
        instruction,
        history,
        JSON.stringify({ genui: row.genui, html_artifact: meta }, null, 2),
      ][tab],
    );
    return;
  }
  if (!artifact) {
    showText(
      invalid
        ? "作品未运行\n\n" +
            (example.label === "输出截断"
              ? "回答缺少结尾围栏。"
              : "同一回答包含卡片和 HTML 作品。") +
            "查看原始回答可核对格式。"
        : rich
          ? "沿用 GenUI 卡片路径。以下是卡片摘要。\n\n" + history
          : row.content,
    );
    return;
  }
  const frame = document.createElement("iframe");
  frame.title = "隔离作品";
  frame.sandbox = "allow-scripts";
  frame.referrerPolicy = "no-referrer";
  const channel = new MessageChannel();
  port = channel.port1;
  $("state").textContent = "正在启动隔离环境…";
  const fail = (text) => {
    if (port !== channel.port1) return;
    clearTimeout(timer);
    port.close();
    port = null;
    showText(text);
    $("state").textContent = "运行已停止";
  };
  timer = setTimeout(() => fail("加载超时"), 8000);
  port.onmessage = ({ data }) => {
    if (port !== channel.port1 || typeof data?.text !== "string") return;
    if (data.kind === "error") fail(data.text);
    else if (data.kind === "ready") {
      clearTimeout(timer);
      $("state").textContent =
        "隔离运行中　·　正文第 " +
        meta.first_line +
        "–" +
        meta.last_line +
        " 行";
    }
  };
  frame.onload = () => {
    if (port === channel.port1)
      frame.contentWindow.postMessage(
        { source: artifact.source, mode: artifact.mode, dark: false },
        "*",
        [channel.port2],
      );
  };
  frame.src = "/frame";
  view.append(frame);
}
samples.forEach(({ label }, i) => {
  const b = document.createElement("button");
  const num = document.createElement("span");
  num.textContent = String(i + 1).padStart(2, "0");
  b.append(num, label);
  b.onclick = () => {
    current = i;
    show();
  };
  $("cases").append(b);
});
[...$("tabs").children].forEach(
  (b, i) =>
    (b.onclick = () => {
      tab = i;
      show();
    }),
);
$("reload").onclick = show;
show();
