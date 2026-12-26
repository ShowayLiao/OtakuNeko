// Lab-only host. User documents never pass through this HTTP server.
import { createServer } from "node:http";
import { randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { symbols } from "../../src/features/Artifacts/ui-kit/icons.server.mjs";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");
const port = Number(process.argv[2] || 4373);
const protocolLab = process.argv.includes("--protocol");
const bundle = await build({
  entryPoints: [fileURLToPath(new URL("./frame.mjs", import.meta.url))],
  bundle: true,
  external: ["module", "node:module"],
  define: {
    "globalThis.process": "undefined",
    "globalThis.__GUEST_SOURCE__": JSON.stringify(await read("guest.mjs")),
  },
  write: false,
  format: "iife",
  platform: "browser",
  target: "es2022",
  minify: false,
  supported: { "inline-script": false },
});
const script = bundle.outputFiles[0].text;
const protocolScript = protocolLab
  ? (
      await build({
        entryPoints: [
          fileURLToPath(new URL("../neko-protocol/app.mjs", import.meta.url)),
        ],
        bundle: true,
        write: false,
        platform: "browser",
        target: "es2022",
      })
    ).outputFiles[0].text
  : null;
if (/<\/script/i.test(script)) throw new Error("Unexpected script terminator");
const themeCss = await read("../../src/app/design-tokens.css");
const kit = await read("../../src/features/Artifacts/ui-kit/kit.css");
const sheet = await read("frame.css");
const sprite =
  '<svg width="0" height="0" aria-hidden="true" style="position:absolute">' +
  symbols +
  "</svg>";
const files = new Map([
  ["/", protocolLab ? "../neko-protocol/index.html" : "index.html"],
  ...(protocolLab
    ? [
        ["/protocol.css", "../neko-protocol/protocol.css"],
        ["/protocol.mjs", "../neko-protocol/app.mjs"],
      ]
    : []),
  ["/host.css", "host.css"],
  ["/host.mjs", "host.mjs"],
  ["/examples.mjs", "examples.mjs"],
  ["/logo.svg", "../../public/icons/nekomeow-icon.svg"],
]);
const base =
  "default-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'; connect-src 'none'; ";
const types = {
  mjs: "text/javascript",
  html: "text/html",
  css: "text/css",
  svg: "image/svg+xml",
};
createServer(async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader(
    "Permissions-Policy",
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), clipboard-read=(), fullscreen=()",
  );
  if (req.headers.host !== "127.0.0.1:" + port || req.method !== "GET") {
    res.writeHead(403).end();
    return;
  }
  if (req.url === "/frame") {
    const nonce = randomBytes(24).toString("base64");
    res.setHeader(
      "Content-Security-Policy",
      base +
        "sandbox allow-scripts; frame-ancestors 'self'; img-src data:; style-src 'unsafe-inline'; script-src 'nonce-" +
        nonce +
        "' 'wasm-unsafe-eval'",
    );
    res.setHeader("Content-Type", "text/html; charset=utf-8");
    res.end(
      '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>' +
        themeCss +
        kit +
        sheet +
        "</style><body>" +
        sprite +
        '<main id="preview"></main><script nonce="' +
        nonce +
        '">' +
        script +
        "</script></body></html>",
    );
    return;
  }
  const file = files.get(req.url);
  if (!file) {
    res.writeHead(404).end();
    return;
  }
  res.setHeader(
    "Content-Security-Policy",
    base +
      "frame-src 'self'; frame-ancestors 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'",
  );
  res.setHeader(
    "Content-Type",
    types[file.split(".").pop()] + "; charset=utf-8",
  );
  try {
    res.end(
      req.url === "/protocol.mjs"
        ? protocolScript
        : (await read(file)).replace("<!--sprite-->", sprite),
    );
  } catch {
    res.writeHead(500).end();
  }
}).listen(port, "127.0.0.1", () =>
  console.log("Neko Runtime · http://127.0.0.1:" + port),
);
