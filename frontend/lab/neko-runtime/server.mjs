// Lab-only host. User documents never pass through this HTTP server.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import {
  buildFrame,
  sprite,
} from "../../src/features/Artifacts/runtime/build.mjs";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");
const port = Number(process.argv[2] || 4373);
const protocolLab = process.argv.includes("--protocol");
const frame = await buildFrame();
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
    res.setHeader("Content-Security-Policy", frame.policy);
    res.setHeader("Content-Type", "text/html; charset=utf-8");
    res.end(frame.html);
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
