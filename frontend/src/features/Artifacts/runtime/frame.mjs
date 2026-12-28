import DOMPurify from "dompurify";
import variant from "@jitl/quickjs-singlefile-mjs-release-sync";
import { newQuickJSWASMModuleFromVariant } from "quickjs-emscripten-core";
import { mount } from "../ui-kit/runtime.mjs";
import { bridge } from "./bridge.mjs";

const root = document.getElementById("preview");
const allowed =
  "main article section header footer nav aside figure figcaption div span h1 h2 h3 h4 h5 h6 p a small em strong b i u s mark code pre blockquote ol ul li dl dt dd br hr details summary dialog time button label input textarea option select progress meter table thead tbody tfoot tr td th caption canvas img svg g path rect line circle ellipse polygon polyline text tspan".split(
    " ",
  );
const attrs =
  "id name class title style role type value placeholder step min max checked disabled selected hidden open rows cols colspan rowspan width height src alt viewBox viewbox d x y x1 y1 x2 y2 cx cy r rx ry fill stroke stroke-width stroke-dasharray opacity points transform text-anchor".split(
    " ",
  );
let cost = 0;
let canvases = 0;
function countCanvas() {
  if (++canvases > 8) throw Error("画布数量超限");
}
function reserve(count) {
  cost += count;
  if (cost > 2500) throw Error("作品节点总量超过 2500");
}
function clean(html) {
  const fragment = DOMPurify.sanitize(html, {
    ALLOWED_TAGS: allowed,
    ALLOWED_ATTR: attrs,
    RETURN_DOM_FRAGMENT: true,
  });
  const elements = fragment.querySelectorAll("*");
  reserve(elements.length);
  for (const el of elements) {
    if (el.hasAttribute("name")) {
      if (el.localName === "input" && el.type === "radio" && el.name)
        el.name = "artifact-radio-" + el.name;
      else el.removeAttribute("name");
    }
    if (
      el.hasAttribute("src") &&
      !(
        el.localName === "img" &&
        /^data:image\/(png|jpeg|gif|webp);base64,/i.test(el.getAttribute("src"))
      )
    )
      el.removeAttribute("src");
    if (
      el.localName === "input" &&
      ![
        "text",
        "search",
        "number",
        "range",
        "radio",
        "checkbox",
        "color",
        "button",
        "date",
        "time",
      ].includes(el.type)
    )
      el.type = "text";
    if (el.localName === "canvas") {
      countCanvas();
      el.width = Math.min(1024, el.width);
      el.height = Math.min(1024, el.height);
    }
    if (
      el.hasAttribute("data-chart") &&
      (el.dataset.values?.length || 0) > 4096
    )
      el.removeAttribute("data-chart");
  }
  return fragment;
}
function prepare({ source, mode, dark }) {
  if (typeof source !== "string" || source.length > 131072)
    throw Error("作品超过 128 Ki 字符");
  document.documentElement.dataset.appearance = dark ? "dark" : "light";
  const doc = new DOMParser().parseFromString(source, "text/html");
  const styles = Array.from(
    doc.querySelectorAll("style"),
    (el) => el.textContent,
  );
  const scripts = [];
  let blocked = doc.querySelectorAll(
    "iframe,object,embed,link,meta[http-equiv],base,form,[href],img:not([src^='data:'])",
  ).length;
  for (const script of doc.querySelectorAll("script")) {
    if (
      script.hasAttribute("src") ||
      !["", "text/javascript", "application/javascript"].includes(script.type)
    )
      blocked++;
    else scripts.push(script.textContent);
    script.remove();
  }
  doc.querySelectorAll("style").forEach((el) => el.remove());
  // Inline handlers become guest listeners. They never enter the browser as attributes.
  let count = 0;
  const inline = [];
  for (const el of doc.body.querySelectorAll("*")) {
    el.removeAttribute("data-nk-bind");
    for (const attribute of Array.from(el.attributes)) {
      const name = attribute.name;
      if (!name.startsWith("on")) continue;
      if (
        /^on(click|input|change|keydown|keyup|pointerdown|pointermove|pointerup)$/.test(
          name,
        )
      ) {
        if (!el.dataset.nkBind) el.dataset.nkBind = String(++count);
        inline.push(
          "document.querySelector('[data-nk-bind=\"" +
            el.dataset.nkBind +
            '"]\')?.addEventListener("' +
            name.slice(2) +
            '",function(event){\n' +
            attribute.value +
            "\n})",
        );
      } else blocked++;
      el.removeAttribute(name);
    }
  }
  if (inline.length + scripts.length > 64)
    throw Error("脚本和内联事件数量超限");
  const style = document.createElement("style");
  style.textContent = styles.join("\n");
  document.head.append(style);
  root.className = mode === "free" ? "" : "neko";
  root.replaceChildren(clean(doc.body.innerHTML));
  return { blocked, scripts: [...inline, ...scripts] };
}

async function run(config, port) {
  const report = (kind, text) =>
    port.postMessage({ kind, text: String(text).slice(0, 450) });
  let stop,
    failed = false,
    logCount = 0;
  function fail(error) {
    if (failed) return;
    failed = true;
    report("error", error.message || "运行异常");
    stop?.();
  }
  try {
    const { scripts, blocked } = prepare(config);
    if (blocked)
      report("warn", "已忽略 " + blocked + " 个外部资源、导航或不支持的元素");
    const kit = mount(root, reserve);
    if (!scripts.length) {
      report("ready", "静态预览");
      return;
    }
    const engine = await newQuickJSWASMModuleFromVariant(variant);
    const vm = engine.newContext();
    vm.runtime.setMemoryLimit(16 * 1024 * 1024);
    vm.runtime.setMaxStackSize(384 * 1024);
    let deadline, calls, dispatchFn;
    const expired = () => performance.now() > deadline;
    vm.runtime.setInterruptHandler(expired);
    const api = bridge(
      root,
      kit,
      clean,
      countCanvas,
      (event) => {
        if (!failed)
          execute(() =>
            vm
              .newString(JSON.stringify(event))
              .consume((arg) => vm.callFunction(dispatchFn, vm.undefined, arg)),
          );
      },
      (text) => {
        if (++logCount <= 60) report("log", text);
      },
    );
    stop = () => {
      api.dispose();
      kit.destroy();
      dispatchFn?.dispose();
      vm.dispose();
    };
    function unwrap(result) {
      if (!result.error) return result.value;
      const message = result.error.consume((err) => {
        if (expired()) return "脚本运行超时，已终止";
        const text = vm.getString(err);
        if (vm.typeof(err) !== "object" || vm.eq(err, vm.null)) return text;
        const stack = vm.getProp(err, "stack").consume((s) => vm.getString(s));
        const at = stack.match(/artifact-(\d+)\.js:(\d+)/);
        return at ? "脚本 " + at[1] + " 第 " + at[2] + " 行 · " + text : text;
      });
      throw Error(expired() ? "脚本运行超时，已终止" : message);
    }
    let windowStart = performance.now(),
      busyTime = 0;
    function execute(fn) {
      const start = performance.now();
      if (start - windowStart > 1000) {
        windowStart = start;
        busyTime = 0;
      }
      if (busyTime > 600) return fail(Error("脚本持续占用超限"));
      deadline = start + 220;
      calls = 0;
      try {
        unwrap(fn()).dispose();
        const jobs = unwrap(vm.runtime.executePendingJobs(100));
        if (jobs === 100) throw Error("异步任务超限");
        busyTime += performance.now() - start;
        if (expired()) throw Error("脚本运行超时，已终止");
      } catch (error) {
        fail(error);
      }
    }
    vm.newFunction("__send", (arg) => {
      try {
        if (++calls > 5000 || expired()) throw Error("单次交互超限");
        if (!arg || vm.typeof(arg) !== "string") throw Error("无效的调用");
        const raw = vm.getString(arg);
        if (raw.length > 131072) throw Error("参数过长");
        const value = api.handle(JSON.parse(raw));
        const reply = JSON.stringify({ value });
        if (reply.length > 131072) throw Error("结果过长");
        return vm.newString(reply);
      } catch (error) {
        return vm.newString(JSON.stringify({ error: error.message }));
      }
    }).consume((fn) => vm.setProp(vm.global, "__send", fn));
    deadline = performance.now() + 500;
    dispatchFn = unwrap(
      vm.evalCode(globalThis.__GUEST_SOURCE__, "runtime.js", {
        type: "global",
      }),
    );
    let index = 0;
    for (const script of scripts) {
      execute(() =>
        vm.evalCode(script, "artifact-" + ++index + ".js", { type: "global" }),
      );
      if (failed) return;
    }
    execute(() =>
      vm
        .newString('{"kind":"ready"}')
        .consume((arg) => vm.callFunction(dispatchFn, vm.undefined, arg)),
    );
    if (!failed) report("ready", "JavaScript");
  } catch (error) {
    fail(error);
  }
}

window.addEventListener(
  "message",
  (event) => {
    if (parent !== window && event.source === parent && event.ports.length === 1)
      void run(event.data, event.ports[0]);
  },
  { once: true },
);
