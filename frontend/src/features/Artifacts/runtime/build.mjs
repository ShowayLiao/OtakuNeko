// Only trusted code and the local Kit are bundled. A work never enters this document.
import { build } from "esbuild";
import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { symbols } from "../ui-kit/icons.server.mjs";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");
export const sprite =
  '<svg width="0" height="0" aria-hidden="true" style="position:absolute">' +
  symbols +
  "</svg>";

export async function buildFrame() {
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
    minify: true,
    supported: { "inline-script": false },
  });
  const script = bundle.outputFiles[0].text;
  if (/<\/script/i.test(script))
    throw new Error("Unexpected script terminator");
  const hash = createHash("sha256").update(script).digest("base64");
  const policy =
    "default-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'; connect-src 'none'; sandbox allow-scripts; frame-ancestors 'self'; img-src data:; style-src 'unsafe-inline'; script-src 'sha256-" +
    hash +
    "' 'wasm-unsafe-eval'";
  const css = (
    await Promise.all(
      ["../../../app/design-tokens.css", "../ui-kit/kit.css", "frame.css"].map(
        read,
      ),
    )
  ).join("\n");
  const html =
    '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>' +
    css +
    "</style><body>" +
    sprite +
    '<main id="preview"></main><script>' +
    script +
    "</script></body></html>";
  return { html, policy };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { html, policy } = await buildFrame();
  await writeFile(
    new URL("../../../../public/artifact-frame.html", import.meta.url),
    html,
  );
  process.stdout.write(policy);
}
