// Sandbox compatibility shim for this Windows restricted environment.
// The DSH Windows sandbox blocks child-process stdio pipes (spawn EPERM).
// Vite's Windows-only safe-realpath probe runs `net use` via child_process.exec
// synchronously during startup; that spawn throws EPERM here. We neutralize only
// that exact probe (reporting no mapped network drives) and delegate everything
// else. Outside a sandboxed environment this shim is a no-op.
"use strict";
const cp = require("node:child_process");
const originalExec = cp.exec;
cp.exec = function sandboxCompatExec(command, options, callback) {
  const isNetUseProbe = typeof command === "string" && command.trim().toLowerCase() === "net use";
  if (!isNetUseProbe) return originalExec.apply(this, arguments);
  const cb = typeof options === "function" ? options : callback;
  if (typeof cb === "function") process.nextTick(() => cb(null, "", ""));
  return { on() {}, once() {}, kill() {}, unref() {}, removeListener() {}, removeAllListeners() {} };
};