// Loaded as source in the guest VM only. The host bridge accepts JSON, never handles.
(() => {
  const send = globalThis.__send;
  delete globalThis.__send;
  function rpc(...args) {
    const reply = JSON.parse(send(JSON.stringify(args)));
    if (reply.error) throw Error(reply.error);
    return reply.value;
  }
  const elements = new Map(),
    listeners = new Map(),
    timers = new Map();
  let next = 0;
  const ref = (id) => {
    if (!id) return null;
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  };
  function listen(el, type, handler, replace = false) {
    if (typeof handler !== "function" && handler !== null)
      throw TypeError("Expected function");
    const key = el.key + ":" + type;
    if (!listeners.has(key)) {
      rpc("listen", el.key, type);
      listeners.set(key, new Set());
    }
    const group = listeners.get(key);
    if (replace) group.clear();
    if (handler) group.add(handler);
  }
  class Element {
    constructor(key) {
      this.key = key;
      this.style = new Proxy(
        {},
        {
          get: (_, prop) =>
            prop === "setProperty"
              ? (name, v) => rpc("css", key, name, String(v))
              : rpc("css", key, prop),
          set: (_, prop, v) => {
            rpc("css", key, prop, String(v));
            return true;
          },
        },
      );
      this.classList = Object.fromEntries(
        ["add", "remove", "toggle", "contains"].map((op) => [
          op,
          (...args) => rpc("class", key, op, args),
        ]),
      );
      this.dataset = new Proxy(
        {},
        {
          get: (_, k) => rpc("data", key, k),
          set: (_, k, v) => {
            rpc("data", key, k, String(v));
            return true;
          },
        },
      );
    }
    querySelector(q) {
      return ref(rpc("query", this.key, q));
    }
    querySelectorAll(q) {
      return rpc("all", this.key, q).map(ref);
    }
    get children() {
      return rpc("children", this.key).map(ref);
    }
    get parentElement() {
      return ref(rpc("parent", this.key));
    }
    getAttribute(k) {
      return rpc("attr", this.key, k);
    }
    setAttribute(k, v) {
      rpc("attr", this.key, k, String(v));
    }
    removeAttribute(k) {
      rpc("attr", this.key, k, null);
    }
    appendChild(child) {
      rpc("append", this.key, child.key);
      return child;
    }
    append(...args) {
      for (const item of args) {
        if (typeof item === "string") rpc("text", this.key, item);
        else this.appendChild(item);
      }
    }
    remove() {
      rpc("remove", this.key);
    }
    addEventListener(type, cb) {
      listen(this, type, cb);
    }
    removeEventListener(type, cb) {
      listeners.get(this.key + ":" + type)?.delete(cb);
    }
    getContext(type) {
      if (type !== "2d" || this.tagName !== "CANVAS") return null;
      return new Proxy(
        { canvas: this },
        {
          get: (target, k) =>
            k === "canvas" ? this : (...args) => rpc("draw", this.key, k, args),
          set: (_, k, v) => {
            rpc("paint", this.key, k, v);
            return true;
          },
        },
      );
    }
  }
  for (const key of [
    "textContent",
    "innerText",
    "innerHTML",
    "value",
    "checked",
    "disabled",
    "hidden",
    "className",
    "id",
    "title",
    "width",
    "height",
    "tagName",
    "clientWidth",
    "clientHeight",
    "offsetWidth",
    "offsetHeight",
    "max",
    "min",
  ]) {
    Object.defineProperty(Element.prototype, key, {
      get() {
        return rpc("get", this.key, key);
      },
      set(v) {
        rpc("set", this.key, key, v);
      },
    });
  }
  for (const type of [
    "click",
    "input",
    "change",
    "keydown",
    "keyup",
    "pointermove",
    "pointerdown",
    "pointerup",
    "submit",
  ]) {
    Object.defineProperty(Element.prototype, "on" + type, {
      set(cb) {
        listen(this, type, cb, true);
      },
    });
  }
  const root = ref(1),
    ready = [];
  const document = {
    body: root,
    documentElement: root,
    readyState: "loading",
    getElementById: (id) => ref(rpc("id", 1, id)),
    querySelector: (q) => (q === "body" ? root : root.querySelector(q)),
    querySelectorAll: (q) => root.querySelectorAll(q),
    createElement: (name) => ref(rpc("create", 1, name)),
    addEventListener: (type, fn) =>
      type === "DOMContentLoaded"
        ? ready.push(fn)
        : root.addEventListener(type, fn),
    removeEventListener: (type, fn) => root.removeEventListener(type, fn),
  };
  function schedule(handler, delay, repeat) {
    if (typeof handler !== "function") throw TypeError("Expected function");
    const id = ++next;
    rpc("timer", id, Number(delay) || 0, repeat);
    timers.set(id, { handler, repeat });
    return id;
  }
  function cancel(id) {
    timers.delete(id);
    rpc("clear", id);
  }
  const Neko = {
    toast: (t) => rpc("toast", 1, String(t)),
    chart: (el, kind, data, unit = "") =>
      rpc("chart", el.key, kind, data, unit),
    icon: (name) => ref(rpc("icon", 1, name)),
    table: (el) => rpc("table", el.key),
  };
  Object.assign(globalThis, {
    window: globalThis,
    alert: Neko.toast,
    document,
    root,
    Neko,
    console: {
      log: (...args) => rpc("log", 1, args.join(" ")),
      warn: (...args) => rpc("log", 1, args.join(" ")),
      error: (...args) => rpc("log", 1, args.join(" ")),
    },
    addEventListener: (type, cb) =>
      type === "load" ? ready.push(cb) : document.addEventListener(type, cb),
    setInterval: (fn, delay, ...args) =>
      schedule(() => fn(...args), delay, true),
    setTimeout: (fn, delay, ...args) =>
      schedule(() => fn(...args), delay, false),
    clearTimeout: cancel,
    clearInterval: cancel,
    requestAnimationFrame: (fn) => schedule(() => fn(Date.now()), 16, false),
    cancelAnimationFrame: cancel,
  });
  return (payload) => {
    const { kind, id, type, detail } = JSON.parse(payload);
    if (kind === "ready") {
      document.readyState = "complete";
      for (const fn of ready) fn();
      globalThis.onload?.();
    } else if (kind === "timer") {
      const item = timers.get(id);
      if (item && !item.repeat) timers.delete(id);
      item?.handler();
    } else {
      const self = ref(id);
      const event = {
        ...detail,
        type,
        currentTarget: self,
        target: ref(detail.target),
        preventDefault() {},
      };
      for (const fn of listeners.get(id + ":" + type) || [])
        fn.call(self, event);
    }
  };
})();
