import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { charts, icons, modules, help, summary } from "./manifest.mjs";
import { mount } from "./runtime.mjs";

const css = readFileSync(
  resolve("src/features/Artifacts/ui-kit/kit.css"),
  "utf8",
);
const root = document.createElement("main");
const mounts: ReturnType<typeof mount>[] = [];
function fixture(html: string) {
  document.body.append(root);
  root.innerHTML = html;
  const api = mount(root);
  mounts.push(api);
  return api;
}
afterEach(() => {
  for (const app of mounts.splice(0)) app.destroy();
  root.remove();
});

describe("Neko Kit API & model catalog", () => {
  it("resolves all published classes and theme tokens", () => {
    for (const item of Object.values(modules)) {
      if ("classes" in item) {
        for (const name of item.classes.split(" ")) {
          expect(css).toMatch(new RegExp("\\." + name + "(?![\\w-])"));
        }
      }
    }
    for (const token of modules.type.tokens.split(" "))
      expect(css).toContain("--" + token + ":");
    expect(new Set(icons).size).toBe(icons.length);
    expect(summary).toContain("Neko.chart");
    expect(() => help("__proto__")).toThrow();
  });

  it.each(Object.entries(modules))("mounts the %s example", (name, item) => {
    fixture(item.example);
    expect(help(name)).toContain(item.example);
    expect(root.childElementCount).toBeGreaterThan(0);
    if (name === "chart" || name === "icon")
      expect(root.querySelector("svg")).toBeTruthy();
  });

  it.each(charts)(
    "replaces the %s chart and treats labels as plain text",
    (kind) => {
      const kit = fixture("<div></div>");
      const host = root.firstElementChild!;
      kit.chart(host, kind, { "<img src=x>": 8, B: 12 });
      expect(host.querySelector("svg")?.getAttribute("aria-label")).toContain(
        "<img src=x>",
      );
      expect(host.querySelector("img")).toBeNull();
      kit.chart(host, kind, { next: 20 });
      expect(host.querySelectorAll("svg")).toHaveLength(1);
      kit.chart(host, kind, { bad: NaN });
      expect(host.textContent).toContain("暂无");
    },
  );

  it("keeps controls local, even when list scopes are nested", () => {
    const list =
      "<input data-search><div data-items><div>A</div><div>B</div></div>";
    fixture(
      "<div data-list>" + list + "<div data-list>" + list + "</div></div>",
    );
    const search = root.querySelectorAll("input")[1];
    search.value = "b";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(root.querySelectorAll("[data-items] > :not([hidden])")).toHaveLength(
      3,
    );
  });

  it("disposes event listeners and transient notices", () => {
    const kit = fixture("<button data-toggle></button>");
    const button = root.querySelector("button")!;
    kit.toast("<img src=x>");
    expect(root.querySelector("img")).toBeNull();
    kit.destroy();
    button.click();
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(root.querySelector("[role=status]")).toBeNull();
  });
});

it("bounds pagination and disables old buttons after destroy", () => {
  const app = fixture(
    '<div data-list data-size="1"><div data-items>' +
      "<b>x</b>".repeat(12) +
      "</div>" +
      "<nav data-pages></nav>".repeat(4) +
      "</div>",
  );
  expect(root.querySelectorAll("button")).toHaveLength(14);
  const button = root.querySelectorAll("button")[6];
  button.click();
  expect(root.querySelector("[aria-current]")?.textContent).toBe("7");
  app.destroy();
  root.querySelector("button")!.click();
  expect(root.querySelector("[aria-current]")?.textContent).toBe("7");
});
