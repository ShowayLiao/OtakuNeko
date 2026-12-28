// All guest arguments are untrusted JSON. No generic browser property dispatch.
const events =
  "click input change keydown keyup pointerdown pointermove pointerup submit".split(
    " ",
  );
const props =
  "textContent innerText innerHTML value checked disabled hidden className id title width height max min".split(
    " ",
  );
const readable = [
  ...props,
  "tagName",
  "clientWidth",
  "clientHeight",
  "offsetWidth",
  "offsetHeight",
];
const methods =
  "clearRect fillRect strokeRect beginPath moveTo lineTo closePath arc arcTo fill stroke fillText strokeText quadraticCurveTo bezierCurveTo ellipse rect".split(
    " ",
  );
const paint =
  "fillStyle strokeStyle lineWidth lineCap lineJoin font textAlign textBaseline globalAlpha".split(
    " ",
  );
const creatable =
  "div span p strong em b i small h1 h2 h3 ul ol li section article main aside header footer pre code button input label select option textarea progress table thead tbody tr td th canvas".split(
    " ",
  );
const attr =
  /^(?:class|id|title|role|aria-[a-z-]+|data-[a-z0-9-]+|disabled|hidden|value|placeholder|min|max|step|checked)$/;
function requireSafe(condition, message = "超出可用接口范围") {
  if (!condition) throw new Error(message);
}
function string(v) {
  requireSafe(typeof v === "string");
  return v;
}
const scalar = (v) => ["string", "number", "boolean"].includes(typeof v);
export function bridge(root, kit, clean, countCanvas, dispatch, log) {
  const nodes = new Map(),
    ids = new WeakMap(),
    timers = new Map();
  let next = 0;
  function register(node) {
    if (!node) return null;
    if (!ids.has(node)) {
      requireSafe(next < 3000, "节点数量超限");
      ids.set(node, ++next);
      nodes.set(next, node);
    }
    return ids.get(node);
  }
  register(root);
  const controller = new AbortController();
  function handle([op, id, a, b, unit]) {
    if (op === "timer") {
      requireSafe(
        timers.size < 64 && Number.isSafeInteger(id),
        "计时器数量超限",
      );
      const fire = () => {
        if (!b) timers.delete(id);
        dispatch({ kind: "timer", id });
      };
      timers.set(
        id,
        (b ? setInterval : setTimeout)(
          fire,
          Math.min(60000, Math.max(16, Number(a) || 16)),
        ),
      );
      return;
    }
    if (op === "clear") {
      clearTimeout(timers.get(id));
      timers.delete(id);
      return;
    }
    const el = nodes.get(id);
    requireSafe(el);
    switch (op) {
      case "id":
        return register(root.querySelector("#" + CSS.escape(string(a))));
      case "query":
      case "all": {
        requireSafe(string(a).length <= 256);
        return op === "query"
          ? register(el.querySelector(a))
          : Array.from(el.querySelectorAll(a), register);
      }
      case "create":
        requireSafe(creatable.includes(a));
        if (a === "canvas") countCanvas();
        return register(document.createElement(a));
      case "parent":
        return register(el === root ? null : el.parentElement);
      case "children":
        return Array.from(el.children, register);
      case "append":
        requireSafe(nodes.has(a) && a !== 1);
        el.append(nodes.get(a));
        return;
      case "text":
        el.append(string(a));
        return;
      case "remove":
        requireSafe(el !== root);
        el.remove();
        return;
      case "attr": {
        requireSafe(attr.test(string(a)));
        if (b === undefined) return el.getAttribute(a);
        if (b === null) el.removeAttribute(a);
        else el.setAttribute(a, string(b));
        return;
      }
      case "get": {
        requireSafe(readable.includes(a));
        const value = el[a];
        return scalar(value) ? value : null;
      }
      case "set": {
        requireSafe(props.includes(a) && scalar(b));
        if (a === "innerHTML") {
          el.replaceChildren(clean(string(b)));
        } else if (a === "width" || a === "height") {
          requireSafe(
            el instanceof HTMLCanvasElement &&
              Number.isInteger(b) &&
              b > 0 &&
              b <= 1024,
          );
          el[a] = b;
        } else {
          el[a] = b;
        }
        return;
      }
      case "class": {
        requireSafe(
          ["add", "remove", "toggle", "contains"].includes(a) &&
            Array.isArray(b) &&
            b.length <= 24 &&
            b.every(scalar),
        );
        return el.classList[a](...b);
      }
      case "data": {
        requireSafe(/^[a-z][a-zA-Z0-9]*$/.test(string(a)));
        const name =
          "data-" + a.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());
        if (b === undefined) return el.getAttribute(name);
        el.setAttribute(name, string(b));
        return;
      }
      case "css": {
        requireSafe(/^(--)?[a-zA-Z][a-zA-Z-]*$/.test(string(a)));
        const name = a.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());
        if (b === undefined) return el.style.getPropertyValue(name);
        el.style.setProperty(name, string(b));
        return;
      }
      case "listen": {
        requireSafe(events.includes(a));
        el.addEventListener(
          a,
          (e) => {
            if (e.type === "submit") e.preventDefault();
            const detail = {
              target: register(e.target),
              key: e.key,
              offsetX: e.offsetX,
              offsetY: e.offsetY,
              clientX: e.clientX,
              clientY: e.clientY,
            };
            dispatch({ kind: "event", id, type: a, detail });
          },
          { signal: controller.signal },
        );
        return;
      }
      case "draw":
      case "paint": {
        requireSafe(el instanceof HTMLCanvasElement);
        const ctx = el.getContext("2d");
        if (op === "paint") {
          requireSafe(paint.includes(a) && scalar(b));
          ctx[a] = b;
        } else {
          requireSafe(
            methods.includes(a) &&
              Array.isArray(b) &&
              b.length < 12 &&
              b.every(scalar),
          );
          ctx[a](...b);
        }
        return;
      }
      case "log":
        log(string(a).slice(0, 300));
        return;
      case "toast":
        kit.toast(string(a).slice(0, 160));
        return;
      case "icon":
        return register(kit.icon(string(a)));
      case "chart": {
        const data = unit;
        requireSafe(b && typeof b === "object" && Object.keys(b).length <= 120);
        kit.chart(el, string(a), b, string(data));
        return;
      }
      case "table":
        kit.table(el);
        return;
      default:
        throw new Error("未知的作品接口");
    }
  }
  return {
    register,
    handle,
    dispose() {
      controller.abort();
      timers.forEach((id) => clearTimeout(id));
      timers.clear();
      nodes.clear();
    },
  };
}
