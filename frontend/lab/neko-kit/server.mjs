// This server exposes only the fixed, trusted lab fixtures on loopback.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import * as lucide from "lucide-react";
import { icons } from "../../src/features/Artifacts/ui-kit/manifest.mjs";

const kit = "../../src/features/Artifacts/ui-kit/";
const files = new Map([
  ["/", "index.html"],
  ["/design.css", "../../src/app/design-tokens.css"],
  ["/logo.svg", "../../public/icons/nekomeow-icon.svg"],
  ...["playground.css", "app.mjs", "samples.mjs", "coast.svg"].map((name) => [
    "/" + name,
    name,
  ]),
  ...["kit.css", "manifest.mjs", "runtime.mjs", "chart.mjs"].map((name) => [
    "/" + name,
    kit + name,
  ]),
]);
const symbols = icons
  .map((name) => {
    const component =
      lucide[
        name.replace(/(^|-)(\w)/g, (_, dash, letter) => letter.toUpperCase())
      ];
    if (!component) throw new Error("Unknown Lucide icon " + name);
    return (
      '<symbol viewBox="0 0 24 24" id="nk-' +
      name +
      '">' +
      renderToStaticMarkup(
        createElement(component, { width: 24, height: 24, strokeWidth: 1.8 }),
      ) +
      "</symbol>"
    );
  })
  .join("");
const mime = {
  html: "text/html",
  svg: "image/svg+xml",
  mjs: "text/javascript",
  css: "text/css",
};
const port = Number(process.argv[2] || 4371);
createServer(async (req, res) => {
  const file = files.get(req.url);
  if (!file) {
    res.writeHead(404).end();
    return;
  }
  try {
    const body = await readFile(new URL(file, import.meta.url), "utf8");
    res.writeHead(200, {
      "Content-Type": mime[file.split(".").at(-1)] + "; charset=utf-8",
      "Cache-Control": "no-store",
      "Content-Security-Policy":
        "default-src 'none'; script-src 'self'; img-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    });
    res.end(
      file === "index.html" ? body.replace("<!--icons-->", symbols) : body,
    );
  } catch {
    res.writeHead(500).end();
  }
}).listen(port, "127.0.0.1", () =>
  console.log("Neko UI Kit · http://127.0.0.1:" + port),
);
